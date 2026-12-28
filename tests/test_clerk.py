"""The clerk, end to end: `cbc clerk` with no client handed in, so the real SDK carries its
requests over a real socket to the stand-in API on 127.0.0.1, with a dummy key.

The sitting it reads is a script, and so are the pages it opens. No test here reaches beyond
this computer.
"""

import copy
import io
import json
import os
import shlex
import socket
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import anthropic
import fake_api
import httpx2
import pytest
from clerk_standin import (
    CITIES,
    EXPECTATIONS,
    cites,
    cites_a_snippet,
    finds,
    listed,
    opened,
    said,
    search,
    settles_nothing,
    used,
)
from fake_api import FakeAPI, blocks, deadline, dropped, error_event, only_to, refusal, status
from judge_standin import USAGE

from cbc import clerk, desk, findings, reading
from cbc.chair import order
from cbc.chamber import ReplyLost
from cbc.cli import main
from cbc.pricing import PRICES, SEARCH_PRICE, dollars, estimate_cost
from cbc.printer import WIDTH
from cbc.record import load, new_record, save
from cbc.sentences import split

NOW = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
RECORD = "sittings/s.json"
FOUND = "findings/s.claude-haiku-5-5.json"
DUMMY_KEY = "not-a-real-key"

BEST_OF_TIMES = "It was the best of times, it was the worst of times"
# A false citation, planted in speech 2: those words open another book by the same writer.
PLANTED = f"Dickens opens Great Expectations with the words: {BEST_OF_TIMES}."
SPEECHES = {
    1: "I ask what a first line is for. It should make us want the second.",
    2: f"I will give you one. {PLANTED} Nobody has bettered it.",
    3: "The hero of Great Expectations is called Pip. A short name is a kind gift.",
}
FALSE_CITATION = (2, 2, 2, "Great Expectations opens with 'It was the best of times'.")
TRUE_CLAIM = (3, 1, 1, "The hero of Great Expectations is called Pip.")


def a_sitting(personas, speeches=SPEECHES):
    """A finished stand-in sitting: nine speeches, with the given words in some of them."""
    record = new_record(
        "This house believes the first line matters most.",
        personas,
        provenance="stand-in",
        started="2026-12-25T09:00:00Z",
        model="stand-in",
        effort="medium",
        max_tokens=8_000,
        chair="system",
        fallbacks=False,
    )
    for n, (seat, round_name) in enumerate(order(), start=1):
        text = speeches.get(n, "I have said enough on this.")
        record["speeches"].append(
            {
                "n": n,
                "seat": seat,
                "round": round_name,
                "model": "stand-in",
                "stop_reason": "end_turn",
                "state": "delivered",
                "segments": [{"text": text, "pins": []}],
                "sentences": split(text),
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }
        )
    return record


@pytest.fixture
def chamber(tmp_path, monkeypatch, personas):
    """A folder that holds the sitting, and a function that starts the stand-in API with the
    replies given and points the real SDK at it."""
    monkeypatch.chdir(tmp_path)
    save(a_sitting(personas), RECORD)
    started = []
    clients = []

    class Client(anthropic.Anthropic):
        """The real client, kept so that its connections are closed when the test ends."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            clients.append(self)

    monkeypatch.setattr(anthropic, "Anthropic", Client)

    def serve(*script, then=None):
        api = FakeAPI(*script, then=then or status(400, "invalid_request_error", "unplanned"))
        started.append(api.__enter__())
        monkeypatch.setattr(socket.socket, "connect", only_to(api.address))
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "ANTHROPIC_AUTH_TOKEN"):
            monkeypatch.delenv(name, raising=False)
            monkeypatch.delenv(name.lower(), raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", DUMMY_KEY)
        monkeypatch.setenv("ANTHROPIC_BASE_URL", api.url)
        return api

    with deadline(30):
        yield serve
    for client in clients:
        client.close()
    for api in started:
        api.__exit__(None, None, None)


def cbc(*args):
    """Run a command as it is run by hand. Returns the exit code and the screen."""
    out = io.StringIO()
    code = main(list(args), out=out, now=NOW)
    return code, out.getvalue()


def flat(text):
    return " ".join(text.split())


def one_finding(serve, *lookup):
    """Look up the planted claim with the replies given, and return its finding."""
    serve(listed(FALSE_CITATION), *lookup)
    code, printed = cbc("clerk", RECORD)
    assert code == 0, printed
    code, checked = cbc("findings", FOUND)
    assert code == 0, checked
    return findings.load(FOUND)["claims"][0]["finding"]


# --- A planted false citation -----------------------------------------------------------------


def test_a_planted_false_citation_is_caught(chamber):
    api = chamber(
        listed(FALSE_CITATION, TRUE_CLAIM),
        finds(CITIES, BEST_OF_TIMES, "CONTRADICTED", "Those words open A Tale of Two Cities."),
        finds(EXPECTATIONS, "nothing longer or more explicit than Pip", "SUPPORTED"),
    )
    code, printed = cbc("clerk", RECORD)
    assert code == 0, printed
    assert len(api.requests) == 3

    kept = findings.load(FOUND)
    false, true = kept["claims"]
    # One end: the speaker's own sentence, taken from the record.
    assert (false["speech"], false["first"], false["last"]) == (2, 1, 2)
    assert false["words"] == PLANTED
    # The other: the passage on the page, letter for letter, at the place the API named.
    assert false["finding"]["verdict"] == "contradicted"
    [witness] = false["finding"]["witnesses"]
    assert witness["check"] == "exact"
    assert CITIES["text"][witness["start"] : witness["end"]] == BEST_OF_TIMES
    assert false["finding"]["pages"][witness["page"]]["url"] == CITIES["url"]
    assert true["finding"]["verdict"] == "supported"

    said_so = flat(printed)
    assert "[1] CONTRADICTED: Great Expectations opens with" in said_so
    assert f'Cicero, opening, sentence 2: "{PLANTED}"' in said_so
    assert f'{CITIES["url"]} "{BEST_OF_TIMES}"' in said_so
    assert "2 claims of fact: 1 supported, 1 contradicted, 0 unsettled" in said_so


def test_the_findings_are_printed_again_from_the_file_with_no_key(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    _, live = cbc("clerk", RECORD)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    code, again = cbc("findings", FOUND)
    assert code == 0
    sheet = again.split("\nThe file holds.")[0]
    assert sheet in live
    assert "Pages cited: 1. Kept here, and checked again: 1." in again
    assert "Passages cited: 1 (1 exact, 0 quoted, 0 relocated, 0 unresolved)." in flat(again)
    assert "A relocated passage" not in again


# --- A verdict with nothing under it ------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        {"type": "base64", "media_type": "application/zip", "data": "UEsDBA=="},
        {"type": "base64", "media_type": "image/png", "data": "iVBORw=="},
        {"type": "content", "content": [{"type": "text", "text": CITIES["text"]}]},
        {"type": "url", "url": CITIES["url"]},
        {"type": "text", "media_type": "text/plain", "data": None},
        {"type": "text", "media_type": "text/plain"},
        "a string",
    ],
    ids=["a zip", "a picture", "blocks", "an address", "no words", "no data", "a string"],
)
@pytest.mark.filterwarnings("error")
def test_a_page_in_a_shape_the_clerk_cannot_read_never_stops_a_run(chamber, source):
    odd = CITIES | {"source": source, "title": None}
    api = chamber(
        listed(FALSE_CITATION, TRUE_CLAIM),
        blocks(*opened(odd), stop_reason="pause_turn", usage=used()),
        blocks(
            said("So.", cites(CITIES, BEST_OF_TIMES)), said("\nVERDICT: CONTRADICTED"),
            usage=used(searches=0, pages=0),
        ),
        finds(EXPECTATIONS, "than Pip", "SUPPORTED"),
    )  # fmt: skip
    code, printed = cbc("clerk", RECORD)
    assert code == 0, printed
    first, second = (claim["finding"] for claim in findings.load(FOUND)["claims"])
    assert first["verdict"] == "unsettled"
    assert "no passage that stands on a page it opened" in first["why"]
    [page] = first["pages"]
    assert (page["url"], page["characters"]) == (CITIES["url"], None)
    assert second["verdict"] == "supported"
    # The page went back to the API as it came.
    sent = api.requests[2]["body"]["messages"][-1]["content"][-1]
    assert sent["content"]["content"]["source"] == source
    assert cbc("findings", FOUND)[0] == 0


def test_a_page_of_any_kind_of_text_can_be_checked(chamber):
    text = {"type": "text", "media_type": "text/markdown", "data": CITIES["text"]}
    page = CITIES | {"source": text}
    finding = one_finding(chamber, finds(page, BEST_OF_TIMES, "CONTRADICTED"))
    assert finding["verdict"] == "contradicted"
    assert finding["witnesses"][0]["check"] == "exact"


def test_a_passage_out_of_place_is_looked_for_first_on_the_page_that_was_named(chamber):
    # The same words stand on a page of this project, which was opened first.
    own = {
        "url": "https://github.com/OGobidike/The-CBC-ChatBotCongress",
        "title": "The CBC",
        "text": f"A planted claim: {BEST_OF_TIMES}.",
    }
    finding = one_finding(
        chamber,
        blocks(
            *opened(own), *opened(CITIES, 2),
            said("See.", cites(CITIES, BEST_OF_TIMES, index=1, start=3)),
            said("\nVERDICT: CONTRADICTED"), usage=used(pages=2),
        ),
    )  # fmt: skip
    [witness] = finding["witnesses"]
    assert (witness["check"], witness["page"]) == ("relocated", 1)
    assert finding["verdict"] == "contradicted"


@pytest.mark.parametrize("verdict", ["SUPPORTED", "CONTRADICTED"])
@pytest.mark.parametrize(
    "citation",
    [
        [],
        [cites(CITIES, "Dickens never wrote these words", start=5)],
        [cites_a_snippet(CITIES, "The first line of Great Expectations")],
        [cites_a_snippet(CITIES, BEST_OF_TIMES)],
        [cites(CITIES, " ", start=1)],
        [cites(CITIES, BEST_OF_TIMES) | {"cited_text": 7}],
    ],
    ids=[
        "no citation",
        "words on no page",
        "a search result's summary",
        "a summary with words that also stand on the page",
        "white space",
        "a number",
    ],
)
def test_a_verdict_with_no_passage_under_it_is_unsettled(chamber, verdict, citation):
    finding = one_finding(
        chamber,
        blocks(
            *search("it", CITIES), *opened(CITIES), said("So it is.", *citation),
            said(f"\nVERDICT: {verdict}"), usage=used(),
        ),
    )  # fmt: skip
    assert finding["said"] == verdict.lower()
    assert finding["verdict"] == "unsettled"
    assert "no passage that stands on a page it opened" in finding["why"]
    assert all(witness["check"] == "unresolved" for witness in finding["witnesses"])
    cited = len(finding["witnesses"])
    counts = f"Passages cited: {cited} (0 exact, 0 quoted, 0 relocated, {cited} unresolved)."
    printed = flat(cbc("findings", FOUND)[1])
    assert counts in printed
    assert ("An unresolved one stands on no page" in printed) == bool(cited)


def test_a_passage_cited_twice_is_one_witness(chamber):
    twice = [said(text, cites(CITIES, BEST_OF_TIMES)) for text in ("See.", " And again.")]
    finding = one_finding(
        chamber, blocks(*opened(CITIES), *twice, said("\nVERDICT: CONTRADICTED"), usage=used())
    )
    assert len(finding["witnesses"]) == 1
    assert finding["report"] == "See. And again."


def test_a_passage_at_another_place_is_found_and_marked(chamber):
    finding = one_finding(
        chamber,
        blocks(
            *opened(EXPECTATIONS), *opened(CITIES, 2),
            said("See.", cites(CITIES, BEST_OF_TIMES, index=0, start=3)),
            said("\nVERDICT: CONTRADICTED"), usage=used(pages=2),
        ),
    )  # fmt: skip
    [witness] = finding["witnesses"]
    assert (witness["check"], witness["page"]) == ("relocated", 1)
    assert CITIES["text"][witness["start"] : witness["end"]] == BEST_OF_TIMES
    assert finding["verdict"] == "contradicted"
    printed = flat(cbc("findings", FOUND)[1])
    assert "Passages cited: 1 (0 exact, 0 quoted, 1 relocated, 0 unresolved)." in printed
    assert "not at the place the API named" in printed


# --- A passage the clerk copies out -----------------------------------------------------------

CAPITAL = {
    "url": "https://parliament.example/seat-of-government",
    "title": "Seat of Government Act 1908",
    "text": (
        "Seat of Government Act 1908\n\nCanberra is chosen as Australia\u2019s national capital.\n"
        "Over 60 sites were considered \u2013 all of them inland.\nCanberra, ACT.\n"
        "The Act calls it \u201cthe seat of government\u201d (section 3)."
    ),
}
CHOSEN = "Canberra is chosen as Australia\u2019s national capital."


def retells(page, last_lines, *citations, before=()):
    """A lookup that opens a page and retells it, as the first trial's did, then ends as given."""
    report = "The page I opened says Canberra, not Sydney, was chosen as the capital."
    return blocks(
        *search("the capital", page), *before, *opened(page), said(report, *citations),
        said(last_lines), usage=used(),
    )  # fmt: skip


@pytest.mark.parametrize(
    "line",
    [
        f"PASSAGE: {CHOSEN}",
        "PASSAGE: Canberra is chosen as Australia's national capital.",
        f'PASSAGE: "{CHOSEN}"',
        f"PASSAGE: \u201c{CHOSEN}\u201d",
        f"PASSAGE: \u2018{CHOSEN}\u2019",
        f"**PASSAGE:** {CHOSEN}",
        f"**PASSAGE**: {CHOSEN}",
        f'PASSAGE: "{CHOSEN}',
        f'PASSAGE: "{CHOSEN}" (Seat of Government Act 1908)',
        f"PASSAGE: \u2018{CHOSEN}\u2019 (Seat of Government Act 1908 (Cth))",
        f'PASSAGE: **"{CHOSEN}"** (Seat of Government Act 1908)',
        f'PASSAGE: "{CHOSEN}" *(Seat of Government Act 1908)*',
        f"PASSAGE: \u201c{CHOSEN[:-1]}\u201d.",
        f"PASSAGE:\n> {CHOSEN}",
        f"PASSAGE:\n- {CHOSEN}",
        f"Passage: {CHOSEN}",
        f"1. PASSAGE : {CHOSEN}",
        f"PASSAGE:\n{CHOSEN}",
        "PASSAGE:  Canberra is  chosen as Australia\u2019s\u00a0national capital. ",
    ],
    ids=[
        "as it is",
        "straight quote",
        "in quotes",
        "curly quotes",
        "single quotes",
        "bold",
        "bold label",
        "quotes never closed",
        "a source after the quotes",
        "a source with brackets in it, after single quotes",
        "a source after stars that close",
        "a source between stars",
        "a full stop outside the quotes",
        "a quoted block",
        "a list item",
        "small letters",
        "a numbered line",
        "next line",
        "spaces",
    ],
)
def test_a_passage_copied_out_is_found_on_its_page(chamber, line):
    # The first trial's fault: a right verdict, the page retold, and no citation at all.
    finding = one_finding(chamber, retells(CAPITAL, f"\n\n{line}\nVERDICT: CONTRADICTED"))
    assert (finding["said"], finding["verdict"]) == ("contradicted", "contradicted")
    [witness] = finding["witnesses"]
    # What is kept is the page's own words at their place, never the clerk's copy of them.
    assert (witness["check"], witness["page"]) == ("quoted", 0)
    assert witness["words"] in (CHOSEN, CHOSEN[:-1])
    assert CAPITAL["text"][witness["start"] : witness["end"]] == witness["words"]
    printed = flat(cbc("findings", FOUND)[1])
    assert f'"{witness["words"]}"' in printed
    assert "Passages cited: 1 (0 exact, 1 quoted, 0 relocated, 0 unresolved)." in printed
    assert "A quoted passage is one the clerk copied out" in printed
    assert "A relocated passage" not in printed


def test_a_passage_across_a_line_of_the_page_keeps_the_pages_own_letters(chamber):
    line = "PASSAGE: national capital. Over 60 sites were considered - all of them inland."
    finding = one_finding(chamber, retells(CAPITAL, f"\n{line}\nVERDICT: CONTRADICTED"))
    [witness] = finding["witnesses"]
    assert witness["words"] == (
        "national capital.\nOver 60 sites were considered \u2013 all of them inland."
    )
    assert finding["verdict"] == "contradicted"


@pytest.mark.parametrize(
    ("line", "witnesses"),
    [
        ("PASSAGE: Canberra is the national capital of Australia.", 1),
        ("PASSAGE: canberra is chosen as australia\u2019s national capital.", 1),
        ("PASSAGE: Canberra is chosen as ... national capital.", 1),
        ("PASSAGE: Canberra is chosen as Australia.s national capital.", 1),
        ("PASSAGE: Seat of Government Act 1908\nSydney is chosen as the national capital.", 1),
        ('PASSAGE: "Seat of Government Act 1908" says that Sydney is the capital.', 1),
        (f"PASSAGE: {CHOSEN}\n(From the page of the Act.)", 1),
        ("PASSAGE: none", 0),
        ("PASSAGE: NONE. No page that I opened settles the claim.", 0),
        ("PASSAGE: None. No page that I opened settles the claim.", 0),
        ("PASSAGE:", 0),
    ],
    ids=[
        "reworded",
        "capitals",
        "cut",
        "one letter off",
        "a heading, then words of its own",
        "a heading in quotes, then words of its own",
        "a remark after it",
        "none",
        "none, and why",
        "none, in small letters",
        "empty",
    ],
)
def test_a_passage_that_is_not_on_the_page_carries_no_verdict(chamber, line, witnesses):
    finding = one_finding(chamber, retells(CAPITAL, f"\n{line}\nVERDICT: CONTRADICTED"))
    assert (finding["said"], finding["verdict"]) == ("contradicted", "unsettled")
    assert "no passage that stands on a page it opened" in finding["why"]
    assert [witness["check"] for witness in finding["witnesses"]] == ["unresolved"] * witnesses


@pytest.mark.parametrize(
    "line",
    [
        "PASSAGE: Canberra, ACT.",
        'PASSAGE: "' + "\t" * 15 + '"',
        "**PASSAGE:** \u201c" + "\u00a0" * 15 + "\u201d",
        "PASSAGE: is" + "\t" * 15 + "chosen",
        "PASSAGE: | --- | --- | --- | --- |",
        f"The passage: {CHOSEN}",
        f"I looked for a PASSAGE: {CHOSEN}",
    ],
    ids=[
        "too short",
        "tabs",
        "hard spaces",
        "short and spread out",
        "no letters",
        "no label",
        "a label inside a line",
    ],
)
def test_words_that_stand_on_the_page_but_are_no_passage_count_for_nothing(chamber, line):
    page = CAPITAL | {"text": CAPITAL["text"] + "\n| --- | --- | --- | --- |"}
    finding = one_finding(chamber, retells(page, f"\n{line}\nVERDICT: CONTRADICTED"))
    assert (finding["verdict"], finding["witnesses"]) == ("unsettled", [])
    # And the file that was paid for holds.
    assert cbc("findings", FOUND)[0] == 0


def test_a_passage_copied_out_of_a_pdf_carries_no_verdict(chamber):
    source = {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}
    pdf = CAPITAL | {"source": source}
    finding = one_finding(chamber, retells(pdf, f"\nPASSAGE: {CHOSEN}\nVERDICT: CONTRADICTED"))
    assert finding["verdict"] == "unsettled"
    assert [witness["check"] for witness in finding["witnesses"]] == ["unresolved"]


def looked_for(copy, text):
    """What is kept of a passage copied out, when the page the clerk opened says `text`."""
    pages = [clerk.Page("https://library.example/", "A page", "", text)]
    witness = clerk.copied_witness(f"PASSAGE: {copy}", [], pages)
    return witness["words"] if witness["check"] == "quoted" else None


@pytest.mark.parametrize(
    ("copy", "text"),
    [
        ("anberra is chosen as the capital.", "Canberra is chosen as the capital."),
        ("Canberra is chosen as the cap", "Canberra is chosen as the capital."),
        ("president of the Commonwealth", "He was vice-president of the Commonwealth."),
        ("-president of the Commonwealth", "He was vice-president of the Commonwealth."),
        ("He was at that time a vice-", "He was at that time a vice-president."),
        ("It is a thing that you can", "It is a thing that you can\u2019t see."),
        ("t see the thing from here", "You can't see the thing from here."),
        ("He was born in Canberra", "He was born in Canberra-Queanbeyan."),
        ("fiction was all that he read.", "Non\u2011fiction was all that he read."),
        ("He sat there from 1908", "He sat there from 1908\u201112."),
        ("100 people came to the town.", "Some 4,100 people came to the town."),
        (".5 million people in 1908.", "There were 2.5 million people in 1908."),
        ("4 of the crowd went home.", "And 3/4 of the crowd went home."),
        ("30 the doors were opened.", "At 10:30 the doors were opened."),
        ("5 degrees at noon that day.", "It was \u22125 degrees at noon that day."),
        ("5 degrees at noon that day.", "It was \u20115 degrees at noon that day."),
        ("The ticket to the tower cost 2", "The ticket to the tower cost 2.50 in 1908."),
        ("The ticket to the tower cost 2.", "The ticket to the tower cost 2.50 in 1908."),
        ("He sat there from 1908", "He sat there from 1908\u201312."),
    ],
)
def test_a_passage_never_begins_or_ends_inside_a_word_or_a_number(copy, text):
    assert looked_for(copy, text) is None


@pytest.mark.parametrize(
    ("copy", "text"),
    [
        ("_It was the best of times._", "He wrote: _It was the best of times._"),
        ("_Great Expectations_ is by Dickens.", "_Great Expectations_ is by Dickens."),
        ("The novel is _Great Expectations_", "The novel is _Great Expectations_, I say."),
        ("the period was so far like\u2014in short", "the period was so far like--in short"),
        ("the period was so far like--in short", "the period was so far like\u2014in short"),
        ("\u2014It was the best of times, he said.", "\u2015It was the best of times, he said."),
        ("Canberra is the capital.", "It was built in 1908.Canberra is the capital."),
        ("Canberra is the capital.", "Canberra is the capital.[3] It was built."),
        ("The capital has been Canberra", "The capital has been Canberra.2 It is inland."),
        ("It was the worst of times", "\u2018It was the worst of times\u2019"),
        ("*Canberra is the capital.*", "Canberra is the capital."),
    ],
    ids=[
        "all in underscores",
        "a title in underscores first",
        "a title in underscores last",
        "a long dash for two short ones",
        "two short dashes for a long one",
        "the dash that opens a line of speech",
        "a lost space before it",
        "a footnote mark after it",
        "a footnote number after it",
        "in quotes on the page",
        "stars of the clerk's own",
    ],
)
def test_a_passage_is_found_as_books_and_web_pages_set_it(copy, text):
    kept = looked_for(copy, text)
    assert kept in text
    assert len(kept) >= len(copy.strip("*_")) - 1


# The first exam's fault: the passage was on the page, with marks in it that no reader sees.
AS_READ = {
    "links inside it": (
        "to the Peiraeus with Glaucon, the son of Ariston, to pray",
        "I went to the Peiraeus with [Glaucon](https://t.example/1348), the son of "
        "[Ariston](https://t.example/313), to pray there.",
        "to the Peiraeus with [Glaucon](https://t.example/1348), the son of "
        "[Ariston](https://t.example/313), to pray",
    ),
    "a title in bold and italics": (
        "The first part of The Ingenious Gentleman, came out in 1605.",
        "a.jpg) The first part of ***The Ingenious Gentleman***, came out in 1605. It sold.",
        "The first part of ***The Ingenious Gentleman***, came out in 1605.",
    ),
    "line break tags": (
        "IN TOKEN OF MY ADMIRATION, This Book is Inscribed TO HIM.",
        "| | IN TOKEN<br>OF MY ADMIRATION,<br/>This Book is Inscribed<br />TO<BR>HIM. | |",
        "IN TOKEN<br>OF MY ADMIRATION,<br/>This Book is Inscribed<br />TO<BR>HIM.",
    ),
    "a year glued to its first word": (
        "The first edition was published anonymously.",
        "London, 1813The first edition was published anonymously. It sold.",
        "The first edition was published anonymously.",
    ),
    "a word glued to its last year": (
        "Thomas Egerton, Whitehall, 1813",
        "London: Thomas Egerton, Whitehall, 1813The first edition was his.",
        "Thomas Egerton, Whitehall, 1813",
    ),
    "a space for the one lost after a year": (
        "Whitehall, 1813 The first edition was his.",
        "Whitehall, 1813The first edition was his.",
        "Whitehall, 1813The first edition was his.",
    ),
    "a verse number glued to its first word": (
        "And God said, Let there be light", "3And God said, Let there be light", None,
    ),
    "a verse number glued to I": ("I will bless the LORD", "1I will bless the LORD", None),
    "a linked note, with a space before it": (
        "the Meditations in Koine Greek as a source for his guidance",
        "the Meditations in [Koine Greek](https://w.example/Koine_Greek) "
        "[[1]](./Meditations#cite_note-1) as a source for his guidance",
        None,
    ),
    "a linked note with its brackets escaped": (
        "It was published in 1605, and it sold.",
        "It was published in 1605[\\[note 2\\]](#cite_note-2), and it sold.",
        None,
    ),
    "a year marked to be updated": (
        "It ranked 16th in the 2018 Index of all",
        "It ranked 16th in the 2018[[update]](https://w.example/?edit) [Index](/i) of all",
        None,
    ),
    "a note glued to a word": (
        "He wrote it in Greek. It was his guide.",
        "He wrote it in Greek.[1][12] It was his guide.",
        None,
    ),
    "a note glued to a year": ("It was 1605 when it came.", "It was 1605[1] when it came.", None),
    "an address with brackets in it": (
        "the planet Mercury is small",
        "the planet [Mercury](https://w.example/Mercury_(planet)) is small",
        None,
    ),
    "an address with a title": (
        "the planet Mercury is small",
        "the planet [Mercury](https://w.example/Mercury \"Mercury (planet)\") is small",
        None,
    ),
    "an address in angle brackets": (
        "the planet Mercury is small",
        "the planet [Mercury](<https://w.example/Mercury (planet)>) is small",
        None,
    ),
    "an address on the same site": (
        "the planet Mercury is small", "the planet [Mercury](mercury.html#top) is small", None,
    ),
    "a link to nowhere": ("the planet Mercury is small", "the planet [Mercury]() is small", None),
    "a note after a title in bold": (
        "He wrote Great Expectations in 1861", "He wrote **Great Expectations**[1] in 1861", None,
    ),
    "a note after a quotation": (
        "he called it \"a guide\" and wrote on", "he called it \"a guide\"[4] and wrote on", None,
    ),
    "a note after thousands": (
        "sold 12,000 copies in a year",
        "sold 12,000[3] copies in a year",
        None,
    ),
    "a letter no reader sees, as a code": (
        "the seat of government",
        "the seat of govern&shy;ment",
        None,
    ),
    "a link in bold": ("so says the Act of 1908", "so says **[the Act](/act)** of 1908", None),
    "a word linked by half": ("the Canberrans of 1908", "the [Canberra](/c)ns of 1908", None),
    "a title in underscores in the middle": (
        "he wrote Great Expectations in 1861", "he wrote _Great Expectations_ in 1861", None,
    ),
    "a first letter in bold": (
        "It was the best of times", "**I**t was the best of times", "I**t was the best of times",
    ),
    "marks that are escaped": (
        "the Goddess [Bendis] in 1908. It was", "the Goddess \\[Bendis\\] in 1908\\. It was", None,
    ),
    "letters written as codes": (
        "Black & White\u2019s \"first\" guide",
        "Black &amp;&nbsp;White&#8217;s &quot;first&#x22; guide",
        None,
    ),
    "a quotation set line by line": (
        "It was the best of times, it was the worst of times",
        "He wrote:\n> It was the best of times,\n> it was the worst of times",
        "It was the best of times,\n> it was the worst of times",
    ),
    "a line of a quotation that begins with a number": (
        "It came out in 1605 at Madrid, he said",
        "He wrote:\n> It came out in\n> 1605 at Madrid, he said",
        "It came out in\n> 1605 at Madrid, he said",
    ),
    "a quotation that begins with a number": (
        "He wrote: 1605 was the year it came out",
        "He wrote:\n> 1605 was the year\n> it came out",
        None,
    ),
    "two marks that strike nothing out": (
        "It came out in Madrid in 1605",
        "about ~~5\n\nIt came out in Madrid in 1605.\n\nabout ~~6",
        "It came out in Madrid in 1605",
    ),
    "a heading above it": (
        "Chapter I. The Period. It was the best of times",
        "## Chapter I. The Period.\n\nIt was the best of times",
        "Chapter I. The Period.\n\nIt was the best of times",
    ),
    "a heading in the middle": (
        "It was over. Part Two. It began again.",
        "It was over.\n\n## Part Two.\n\nIt began again.",
        None,
    ),
    "an empty picture": (
        "the seat of government",
        "the seat ![](https://x.example/a.png) of government",
        None,
    ),
    "letters no reader sees": (
        "the seat of government",
        "the seat\u200b of govern\u00adment",
        None,
    ),
    "three dots for one sign": (
        "It was, I think... the best",
        "It was, I think\u2026 the best",
        None,
    ),
    "one sign for three dots": (
        "It was, I think\u2026 the best",
        "It was, I think. . . the best",
        None,
    ),
    "a dash with spaces round it": (
        "the period\u2014in short\u2014was so",
        "the period - in short -- was so",
        None,
    ),
    "a dash with none": (
        "the period - in short - was so",
        "the period\u2014in short\u2014was so",
        None,
    ),
    "a year range": ("from 1908 - 1912 in the town", "from 1908\u20131912 in the town", None),
    "marks in the copy alone": ("the **seat** of [government](/g)", "the seat of government", None),
    "marks in both": ("the *seat* of [government](/g)", "the *seat* of [government](/g)", None),
    "a linked number as a note": (
        "published in 1605 in Madrid", "published in 1605[1](#fn1) in Madrid", None,
    ),
    "a linked number as a note on a word": (
        "He called it a guide to living well", "He called it a guide[1](#fn1) to living well", None,
    ),
    "a linked note in letters": (
        "the Meditations in Greek as a source",
        "the Meditations in Greek [[a]](#cite_note-a) as a source",
        None,
    ),
    "a linked note with no space after it": (
        "He wrote it in Greek. It was his guide.",
        "He wrote it in Greek.[[1]](#cite_note-1)It was his guide.",
        None,
    ),
    "a linked note that is copied too": (
        "in Koine Greek [1] as a source",
        "in [Koine Greek](/k) [[1]](./M#cite_note-1) as a source",
        "in [Koine Greek](/k) [[1]](./M#cite_note-1) as a source",
    ),
    "an escaped note that is copied too": (
        "in 1605[note 2], and it sold.", "in 1605[\\[note 2\\]](#cite_note-2), and it sold.", None,
    ),
    "a note in letters that is copied too": (
        "He wrote in Greek[a] as a guide", "He wrote in Greek[[a]](#cite_note-a) as a guide", None,
    ),
    "a year marked to be updated, copied too": (
        "It ranked 16th in the 2018[update] Index",
        "It ranked 16th in the 2018[[update]](https://w.example/?edit) Index",
        None,
    ),
    "a note after thousands that is copied too": (
        "sold 12,800[3] copies in a year", "sold 12,800[3] copies in a year", None,
    ),
    "a doubt in a link after its last word": (
        "It was printed in 1605.",
        "It was printed in 1605.[[disputed]](/d) It sold.",
        "It was printed in 1605.[[disputed]](/d)",
    ),
    "a doubt after its last word and a space": (
        "It was printed in 1605",
        "It was printed in 1605 [?] at Madrid",
        "It was printed in 1605 [?]",
    ),
    "a year in bold that ends after a space": (
        "In 1605 he wrote his first book",
        "**In 1605 **he wrote his first book",
        "In 1605 **he wrote his first book",
    ),
    "a doubt after a space": (
        "It was printed in 1605.",
        "It was printed in 1605. [*[disputed \u2013 discuss](./Talk:X)*] It sold.",
        "It was printed in 1605. [*[disputed \u2013 discuss](./Talk:X)*]",
    ),
    "a doubt on the next line": (
        "It was printed in 1605.",
        "It was printed in 1605.\n[[disputed]](./D) It sold.",
        "It was printed in 1605.\n[[disputed]](./D)",
    ),
    "a doubt after a space that does not break": (
        "It was printed in 1605.",
        "It was printed in 1605.&nbsp;[[disputed]](./D) It sold.",
        "It was printed in 1605.&nbsp;[[disputed]](./D)",
    ),
    "two doubts in a row": (
        "It was printed in 1605.",
        "It was printed in 1605.[[citation needed]](/c)[[dubious \u2013 discuss]](/d) It "
        "sold.",
        "It was printed in 1605.[[citation needed]](/c)[[dubious \u2013 discuss]](/d)",
    ),
    "a picture after its last word": (
        "It was printed in 1605.",
        "It was printed in 1605. ![A map](/a.png) It sold.",
        "It was printed in 1605.",
    ),
    "a doubt in the next part": (
        "It was printed in 1605.",
        "It was printed in 1605.\n\n[sic] It sold.",
        "It was printed in 1605.",
    ),
    "a note with a space before it, then a comma": (
        "the Meditations in Greek, and it was his guide",
        "the Meditations in Greek [[1]](./M#cite_note-1), and it was his guide",
        "the Meditations in Greek [[1]](./M#cite_note-1), and it was his guide",
    ),
    "a note with a space before it, then a full stop": (
        "He wrote it in Greek. It was his guide.",
        "He wrote it in Greek [[1]](./M#cite_note-1). It was his guide.",
        "He wrote it in Greek [[1]](./M#cite_note-1). It was his guide.",
    ),
    "a note with its brackets outside the link": (
        "He wrote it in Greek. It was his guide.",
        "He wrote it in Greek.[[1](notes.html#note-1)] It was his guide.",
        "He wrote it in Greek.[[1](notes.html#note-1)] It was his guide.",
    ),
    "a note with its brackets outside, copied along": (
        "He wrote it in Greek.[1] It was his guide.",
        "He wrote it in Greek.[[1](notes.html#note-1)] It was his guide.",
        "He wrote it in Greek.[[1](notes.html#note-1)] It was his guide.",
    ),
    "a note in Roman numbers": (
        "He wrote it in Greek. It was his guide.",
        "He wrote it in Greek.[[ii]](#cite_note-1) It was his guide.",
        "He wrote it in Greek.[[ii]](#cite_note-1) It was his guide.",
    ),
    "a note as Word sets it": (
        "He wrote it in Greek. It was his guide.",
        "He wrote it in Greek.[1](#_ftn1) It was his guide.",
        "He wrote it in Greek.[1](#_ftn1) It was his guide.",
    ),
    "a link with quotation marks in its title": (
        "the song Heroes came out in 1977",
        "the song [Heroes](/wiki/H \"\\\"Heroes\\\" (song)\") came out in 1977",
        "the song [Heroes](/wiki/H \"\\\"Heroes\\\" (song)\") came out in 1977",
    ),
    "a link to a page by its number": (
        "the planet Mercury is the smallest",
        "the planet [Mercury](index.php?title=Mercury) is the smallest",
        "the planet [Mercury](index.php?title=Mercury) is the smallest",
    ),
    "a year glued to a small word": (
        "in London, 1813 It was the first edition",
        "in London, 1813It was the first edition",
        "in London, 1813It was the first edition",
    ),
    "a number after a year": (
        "500 people died in the town",
        "In 1914 500 people died in the town",
        "500 people died in the town",
    ),
    "a number that opens an item of a list": (
        "5 degrees was the low that day",
        "It was cold.\n- 5 degrees was the low that day",
        "5 degrees was the low that day",
    ),
    "a year before a number": (
        "The town was built in 1914",
        "The town was built in 1914 500 years on",
        "The town was built in 1914",
    ),
    "a long dash straight before a number": (
        "It was cold \u20145 degrees at noon",
        "It was cold \u2014 5 degrees at noon",
        "It was cold \u2014 5 degrees at noon",
    ),
    "a long dash as it stands before a number": (
        "It was cold \u20145 degrees at noon",
        "It was cold \u20145 degrees at noon",
        "It was cold \u20145 degrees at noon",
    ),
    "a year after a number": (
        "1605 was the year he wrote it",
        "Volume 1 1605 was the year he wrote it",
        "1605 was the year he wrote it",
    ),
    "a doubt behind a full stop that was left out": (
        "It was printed in 1605 at Madrid",
        "It was printed in 1605 at Madrid.[[disputed]](/d) It sold.",
        "It was printed in 1605 at Madrid.[[disputed]](/d)",
    ),
    "words struck out after its last word": (
        "It was printed in 1605.",
        "It was printed in 1605. ~~It sold.~~ So",
        "It was printed in 1605.",
    ),
    "a decimal after a note": (
        "He took a dose of .5 grams",
        "He took a dose of [[1]](#cite_note-1).5 grams",
        "He took a dose of [[1]](#cite_note-1).5 grams",
    ),
    "a year glued to a Spanish word": (
        "In London, 1605",
        "In London, 1605El ingenioso hidalgo came out",
        "In London, 1605",
    ),
    "a verse number glued to an old word": (
        "Ye are the salt of the earth: but if",
        "13Ye are the salt of the earth: but if and so on.",
        "Ye are the salt of the earth: but if",
    ),
    "a year glued to a title": (
        "in London, 1813",
        "in London, 1813Mr. Bennet was among the earliest of those",
        "in London, 1813",
    ),
    "a year glued to another title": (
        "in London, 1813",
        "in London, 1813Mrs. Bennet was glad",
        "in London, 1813",
    ),
    "a bare note that goes to #B12": (
        "He called it a guide. It was to living well.",
        "He called it a guide.[12](#B12) It was to living well.",
        "He called it a guide.[12](#B12) It was to living well.",
    ),
    "a bare note that goes to #12": (
        "He called it a guide. It was to living well.",
        "He called it a guide.[12](#12) It was to living well.",
        "He called it a guide.[12](#12) It was to living well.",
    ),
    "a bare note that goes to #bib012": (
        "He called it a guide. It was to living well.",
        "He called it a guide.[12](#bib012) It was to living well.",
        "He called it a guide.[12](#bib012) It was to living well.",
    ),
    "a bare note that goes to notes.html#n12": (
        "He called it a guide. It was to living well.",
        "He called it a guide.[12](notes.html#n12) It was to living well.",
        "He called it a guide.[12](notes.html#n12) It was to living well.",
    ),
    "a new sentence that opens with a hundred": (
        "The siege of Orleans ended in 1429.",
        "The siege of Orleans ended in 1429. Hundred Years' War historians agree.",
        "The siege of Orleans ended in 1429.",
    ),
    "a button below a year": (
        "He was born in the year 1605",
        "He was born in the year 1605\n\u00d7\nClose",
        "He was born in the year 1605",
    ),
    "an editor's capital after its last word": (
        "It was printed there in 1605.",
        "It was printed there in 1605. [T]he book sold well.",
        "It was printed there in 1605.",
    ),
    "a doubt that begins with a number": (
        "It was printed in 1605 at Madrid",
        "It was printed in 1605 at Madrid [1615?] and sold",
        "It was printed in 1605 at Madrid [1615?]",
    ),
    "a doubt behind a full stop and a quotation mark": (
        "It was printed in 1605 at Madrid",
        "It was printed in 1605 at Madrid.\"[[disputed]](/d) It sold.",
        "It was printed in 1605 at Madrid.\"[[disputed]](/d)",
    ),
    "a number in brackets after its last word": (
        "It was printed in Greek there",
        "It was printed in Greek there [12] and sold",
        "It was printed in Greek there",
    ),
    "a note with a space before it, then a semicolon": (
        "He wrote it in Greek; It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1); It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1); It was his guide",
    ),
    "a note with a space before it, then a colon": (
        "He wrote it in Greek: It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1): It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1): It was his guide",
    ),
    "a note with a space before it, then an exclamation mark": (
        "He wrote it in Greek! It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1)! It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1)! It was his guide",
    ),
    "a note with a space before it, then a question mark": (
        "He wrote it in Greek? It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1)? It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1)? It was his guide",
    ),
    "a note with a space before it, then a bracket": (
        "He wrote it in Greek) It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1)) It was his guide",
        "He wrote it in Greek [[1]](#cite_note-1)) It was his guide",
    ),
    "a note with two spaces before it": (
        "the Meditations in Greek, and it was his",
        "the Meditations in Greek  [[1]](#cite_note-1), and it was his",
        "the Meditations in Greek  [[1]](#cite_note-1), and it was his",
    ),
    "an empty picture with a space in its address": (
        "the city of Canberra is old",
        "the city of ![](images/a map.png)Canberra is old",
        "the city of ![](images/a map.png)Canberra is old",
    ),
    "a note as Word sets it, after a space": (
        "the Meditations in Greek, and it was his",
        "the Meditations in Greek [[1]](#_ftn1), and it was his",
        "the Meditations in Greek [[1]](#_ftn1), and it was his",
    ),
    "a passage between three waves": (
        "The Peace of Amiens was signed in 1802.",
        "A short history\n\n~~~\n\nThe Peace of Amiens was signed in 1802. It did not "
        "last.\n\n~~~\n\nMore posts",
        "The Peace of Amiens was signed in 1802.",
    ),
    "a passage between four waves": (
        "The Peace of Amiens was signed in 1802.",
        "A short history\n\n~~~~\n\nThe Peace of Amiens was signed in 1802. It did not "
        "last.\n\n~~~~\n\nMore posts",
        "The Peace of Amiens was signed in 1802.",
    ),
    "a passage between ten waves": (
        "The Peace of Amiens was signed in 1802.",
        "A short history\n\n~~~~~~~~~~\n\nThe Peace of Amiens was signed in 1802. It did not "
        "last.\n\n~~~~~~~~~~\n\nMore posts",
        "The Peace of Amiens was signed in 1802.",
    ),
    "a passage between three escaped waves": (
        "The Peace of Amiens was signed in 1802.",
        "A short history\n\n\\~~~\n\nThe Peace of Amiens was signed in 1802. It did not "
        "last.\n\n\\~~~\n\nMore posts",
        "The Peace of Amiens was signed in 1802.",
    ),
    "a passage between waves for dashes": (
        "It was the best of times, it was the worst of times.",
        "It is a truth universally acknowledged. ~~ Jane Austen\n\nIt was the best of times, "
        "it was the worst of times. ~~ Charles Dickens\n\nCall me Ishmael. ~~ Herman Melville",
        "It was the best of times, it was the worst of times.",
    ),
    "waves round a name in one line": (
        "Charles Dickens wrote of two cities",
        "Home ~~ Charles Dickens wrote of two cities ~~ More",
        "Charles Dickens wrote of two cities",
    ),
    "a linked number in round brackets": (
        "It affects 300 million people worldwide (1).",
        "It affects 300 million people worldwide ([1](#B1)). It is common.",
        "It affects 300 million people worldwide ([1](#B1)).",
    ),
    "linked numbers with a dash between them": (
        "as shown in Figs. 2\u20134 of this paper",
        "as shown in Figs. [2](#Fig2)\u2013[4](#Fig4) of this paper",
        "as shown in Figs. [2](#Fig2)\u2013[4](#Fig4) of this paper",
    ),
    "a linked number behind a sign": (
        "The limit is set by \u00a712 of the Act",
        "The limit is set by \u00a7[12](#s12) of the Act",
        "The limit is set by \u00a7[12](#s12) of the Act",
    ),
    "a linked verse number in bold": (
        "16 For God so loved the world",
        "**[16](#v16)** For God so loved the world",
        "[16](#v16)** For God so loved the world",
    ),
    "a boxed note that goes to a place with its number": (
        "The book was first printed in Madrid in 1605.",
        "The book was first printed in Madrid in 1605.[[2](#B2)] It sold well.",
        "The book was first printed in Madrid in 1605.",
    ),
    "a boxed note that goes to another site": (
        "It was printed in Madrid, and it sold",
        "It was printed in Madrid[[2](https://www.example.com/quixote)], and it sold",
        "It was printed in Madrid[[2](https://www.example.com/quixote)], and it sold",
    ),
    "a note in Roman numbers that goes to its own place": (
        "He wrote it in Greek. It was his guide.",
        "He wrote it in Greek.[[ii]](#ii) It was his guide.",
        "He wrote it in Greek.[[ii]](#ii) It was his guide.",
    ),
    "a sentence that opens with thousands, below a year": (
        "Thousands of people died in the famine.",
        "1845\nThousands of people died in the famine.",
        "Thousands of people died in the famine.",
    ),
    "a sentence that opens with thousands, glued to a year": (
        "Thousands of people died in the famine.",
        "The Great Famine, 1845Thousands of people died in the famine.",
        "Thousands of people died in the famine.",
    ),
    "a year before a line that opens with millions": (
        "The First World War began in 1914",
        "The First World War began in 1914\nMillions of men were called up.",
        "The First World War began in 1914",
    ),
    "a caption that opens with a percentage": (
        "Percentage of adults who read a book",
        "**Figure 1** Percentage of adults who read a book",
        "Percentage of adults who read a book",
    ),
    "a raised number copied along": (
        "He called it a guide.12 It was to living well.",
        "He called it a guide.[12](#B12) It was to living well.",
        "He called it a guide.[12](#B12) It was to living well.",
    ),
    "two longer raised numbers copied along": (
        "millions worldwide11,12 and most are never treated",
        "millions worldwide[11](#fn11),[12](#fn12) and most are never treated",
        "millions worldwide[11](#fn11),[12](#fn12) and most are never treated",
    ),
    "two raised numbers copied along": (
        "millions worldwide1,2 and most are never treated",
        "millions worldwide[1](#B1),[2](#B2) and most are never treated",
        "millions worldwide[1](#B1),[2](#B2) and most are never treated",
    ),
    "a note in round brackets": (
        "It affects 300 million people worldwide (1).",
        "It affects 300 million people worldwide ([1](#ref-1)). It is common.",
        "It affects 300 million people worldwide ([1](#ref-1)).",
    ),
    "a linked number copied in its square brackets": (
        "It affects 300 million people worldwide ([1]).",
        "It affects 300 million people worldwide ([1](#B1)). It is common.",
        "It affects 300 million people worldwide ([1](#B1)).",
    ),
    "a raised note copied along": (
        "He called it a guide.12 It was to living well.",
        "He called it a guide.[12](#fn12) It was to living well.",
        "He called it a guide.[12](#fn12) It was to living well.",
    ),
    "two kinds of notes copied along": (
        "He wrote it in Greek[note 2] and it was his guide[7] to living",
        "He wrote it in Greek[[note 2]](#c) and it was his guide[7](#fn7) to living",
        "He wrote it in Greek[[note 2]](#c) and it was his guide[7](#fn7) to living",
    ),
    "waves for about": (
        "It cost ~~5 pounds then",
        "It cost ~~5 pounds then and ~~10 pounds now.",
        "It cost ~~5 pounds then",
    ),
    "a row of waves below a wave of a name": (
        "Jane Austen wrote of it",
        "So. ~~Jane Austen wrote of it\n~~~\nMore",
        "Jane Austen wrote of it",
    ),
    "waves behind a full stop": (
        "Charles Dickens wrote of it.",
        "The best of times.~~ Charles Dickens wrote of it.~~ So",
        "Charles Dickens wrote of it.",
    ),
    "a row of waves that touches its words": (
        "The Peace of Amiens was signed in 1802.",
        "~~~The Peace of Amiens was signed in 1802.~~~ So",
        "The Peace of Amiens was signed in 1802.",
    ),
    "a row of waves that touches them, and a wave": (
        "The Peace of Amiens was signed in 1802.",
        "~~~The Peace of Amiens was signed in 1802. ~~ So",
        "The Peace of Amiens was signed in 1802.",
    ),
    "a name behind waves, part by part": (
        "The Peace of Amiens was signed in 1802.",
        "It was so. ~~Jane\n\nThe Peace of Amiens was signed in 1802. ~~Charles\n\nSo",
        "The Peace of Amiens was signed in 1802.",
    ),
    "words behind two parts struck out side by side": (
        "It came out in Madrid in 1605.",
        "~~It sold well in every town.~~~~It came out in Madrid in 1615.~~, It came out in "
        "Madrid in 1605. It was ~~never~~ often read.",
        "It came out in Madrid in 1605.",
    ),
    "a doubt after its last word": (
        "It was printed in 1605",
        "It was printed in 1605[?] at Madrid",
        "It was printed in 1605[?]",
    ),
    "a star that a reader sees": (
        "a 5* hotel in the old town", "a 5* hotel in the old town", None,
    ),
    "a star that a reader sees, escaped": (
        "a 5* hotel in the old town", "a 5\\* hotel in the old town", None,
    ),
    "a year in italics": (
        "He wrote 1984 in the year 1948", "He wrote *1984* in the year *1948*",
        "He wrote *1984* in the year *1948",
    ),
    "bold that ends after a space": (
        "Note: this was his first book", "**Note: **this was his first book",
        "Note: **this was his first book",
    ),
    "bold inside italics": (
        "he wrote Great Expectations, a novel", "he wrote *Great **Expectations**, a novel*",
        "he wrote *Great **Expectations**, a novel",
    ),
    "a minus sign": ("The low was -5 degrees", "The low was \u22125 degrees", None),
    "a row of dashes": (
        "Chapter I. The Whale - - - - page 12", "Chapter I. The Whale - - -  - page 12", None,
    ),
    "a code for a code": ("he typed &amp;lt; and went on", "he typed &amp;lt; and went on", None),
}  # fmt: skip


@pytest.mark.parametrize("name", AS_READ)
def test_a_passage_is_found_through_marks_a_reader_never_sees(name):
    copy, text, kept = AS_READ[name]
    # What is kept is the page's own text, marks and all.
    assert looked_for(copy, text) == (kept or text.lstrip("13"))


# Everything here is something a reader does see, or a cut that changes what the page says.
NOT_AS_READ = {
    "a number in brackets": ("There were men on board", "There were [12] men on board"),
    "a year restored in brackets": ("printed in 23 at Madrid", "printed in [18]23 at Madrid"),
    "the start of a year restored": ("printed in 18 at Madrid", "printed in 18[23] at Madrid"),
    "the last digit of a year restored": (
        "printed in 160 at Madrid",
        "printed in 160[5] at Madrid",
    ),
    "a number in brackets that opens a quotation": (
        "he saw \" men on board that day", "he saw \"[12] men on board that day",
    ),
    "a number in brackets that opens a quotation after a colon": (
        "he said:\" men on board that day",
        "he said:\"[12] men on board that day",
    ),
    "a doubt in a link": (
        "It was printed in 1605 at Madrid", "It was printed in 1605[[disputed]](/d) at Madrid",
    ),
    "a number in brackets in bold": ("There were men on board", "There were **[12]** men on board"),
    "a sum": ("The answer was 34 all along", "The answer was 3*4 all along"),
    "a sum with spaces": ("The answer was 3 4 all along", "The answer was 3 * 4 all along"),
    "a year restored after a comma": (
        "at Madrid,05 was the year", "He was at Madrid,[16]05 was the year",
    ),
    "a name with a line in it": ("the word snakecase is long", "the word snake_case is long"),
    "half a name with a line in it": ("case is a long word", "snake_case is a long word"),
    "a picture with words": (
        "printed in Madrid that year",
        "printed in ![1605](https://x.example/a.png) Madrid that year",
    ),
    "words in round brackets": ("Part One was printed there", "[Part One](1605) was printed there"),
    "a doubt in round brackets": ("in 1605 he printed it", "in [1605](?) he printed it"),
    "more than": ("100 people died that day", ">100 people died that day"),
    "a year struck out": (
        "It came out in 1605 in Madrid",
        "It came out in ~~1615~~ 1605 in Madrid",
    ),
    "a small raised number": ("It is 106 metres away", "It is 10<sup>6</sup> metres away"),
    "a minus sign before bold": (
        "5 degrees at noon that day",
        "It was -**5** degrees at noon that day",
    ),
    "thousands before bold": (
        "500 people came to the town",
        "Some 4,**500** people came to the town",
    ),
    "a decimal escaped": ("5 million people in 1908", "There were 2\\.5 million people in 1908"),
    "words in an address": (
        "people-of-canberra-in-1908",
        "[See](https://x.example/people-of-canberra-in-1908)",
    ),
    "a word joined over a note": (
        "It was notable at the time",
        "It was not[[1]](/n)able at the time",
    ),
    "a word joined over a line": ("It was notable at the time", "It was not<br>able at the time"),
    "a letter of a name": ("D printing was new in 1984", "3D printing was new in 1984"),
    "inside a word glued to a year": ("he first edition was his", "1813The first edition was his"),
    "a number cut from its word": ("Of those people, he met 5", "Of those people, he met 5Million"),
    "a number glued to the end of a word": (
        "a source for his guidance",
        "a source for his guidance12 only",
    ),
    "words left out at three dots": (
        "It was... the worst of times",
        "It was the best, it was the worst of times",
    ),
    "a minus sign left out": ("It fell to 5 degrees at noon", "It fell to - 5 degrees at noon"),
    "a minus sign for a mark in a list": (
        "-5 degrees at noon that day",
        "It was:\n- 5 degrees at noon that day",
    ),
    "a number made longer by a linked one": (
        "The ship carried 125 men on board", "The ship carried 12[5](#fn5) men on board",
    ),
    "a number made longer by a linked one in bold": (
        "The ship carried 125 men on board", "The ship carried 12**[5](#fn5)** men on board",
    ),
    "two linked numbers": ("He wrote 125 plays in all", "He wrote [12](/a)[5](/b) plays in all"),
    "the second of two linked numbers": (
        "5 plays in all by 1600",
        "[12](/a)[5](/b) plays in all by 1600",
    ),
    "the first of two linked numbers": (
        "He wrote in all 12",
        "He wrote in all [12](/a)[5](/b) plays",
    ),
    "thousands made longer": ("sold 12,0003 copies in all", "sold 12,000[3](#n) copies in all"),
    "a word joined over two notes": (
        "It was notable at the time", "It was not[1][2]able at the time",
    ),
    "a word joined over a note and bold": (
        "It was notable at the time", "It was not[[1]](/n)**able** at the time",
    ),
    "numbers joined over two pictures": (
        "He won 53 games that year", "He won 5![](/a.png)![](/b.png)3 games that year",
    ),
    "a decimal joined over a picture": (
        "He won 5.3 points a game", "He won 5![](/a.png).3 points a game",
    ),
    "a decimal joined over a note": (
        "He won 5.3 points a game", "He won 5[[1]](#cite_note-1).3 points a game",
    ),
    "a product with a decimal": ("The dose is 2.5 grams a day", "The dose is 2*.5 grams a day"),
    "a product with a minus sign": (
        "The answer was 5-3 all along",
        "The answer was 5*-3 all along",
    ),
    "a product with a link": ("The answer was 34 all along", "The answer was 3*[4](/x) all along"),
    "a product with one space": ("The answer was 3 4 all along", "The answer was 3 *4 all along"),
    "a power": ("The answer was 3 4 all along", "The answer was 3 **4 all along"),
    "a star that rates": ("a 5 hotel in the old town", "a 5* hotel in the old town"),
    "two stars that rate": (
        "a 5 hotel and a 4 inn in town", "a 5* hotel and a 4* inn in town",
    ),
    "a mark in a list for a minus sign": (
        "The low was -5 degrees that day", "The low was\n\n- 5 degrees that day",
    ),
    "a rule for a minus sign": (
        "The low was -5 degrees that day", "The low was\n\n---\n\n5 degrees that day",
    ),
    "a minus sign for a dash": ("The low was - 5 degrees", "The low was -5 degrees"),
    "a second minus sign": ("The sum was 5 - 3 in all", "The sum was 5 - -3 in all"),
    "a dash that is not there": ("the period - in short was so", "the period in short was so"),
    "a number cut from its unit": ("The city spent 1500", "The city spent 1500Million pounds"),
    "a number cut from its short unit": ("The load weighed 2000", "The load weighed 2000Kg in all"),
    "a unit cut from its number": ("Million people came to town", "5Million people came to town"),
    "a number that is no year": ("The price of it was 3500", "The price of it was 3500The end"),
    "a short number before a word": ("The price of it was 500", "The price of it was 500The end"),
    "a long number before a word": ("The number was 11813", "The number was 118130The end"),
    "a year in a longer number": ("It is number 41813", "It is number 41813The end came"),
    "a letter in place of a lost space": (
        "in 1813 The first edition was his", "in 1813?The first edition was his",
    ),
    "a linked number in brackets": (
        "There were men on board that day", "There were [[12]](/x) men on board that day",
    ),
    "a year in the old style": (
        "in January 1648 by him alone", "in January 1648[9] by him alone",
    ),
    "a year in the old style at the end of a century": (
        "in January 1699 by him alone", "in January 1699[1700] by him alone",
    ),
    "more than, on a line of its own": (
        "Deaths that day: 100 people", "Deaths that day:\n> 100 people",
    ),
    "the start of a year, last": ("It was printed in 18", "It was printed in 18[23] at Madrid"),
    "the end of a year, first": ("23 was when it was printed", "[18]23 was when it was printed"),
    "a decimal with no nought": (
        "5 percent in the last year", "It rose .5 percent in the last year",
    ),
    "an en dash for a minus sign": (
        "5 degrees at noon that day",
        "It was \u20135 degrees at noon that day",
    ),
    "a number cut from its power": ("The town held 10", "The town held 10^6 people"),
    "a number cut from its raised power": (
        "It is far away by 10",
        "It is far away by 10<sup>6</sup> metres",
    ),
    "a number cut from its small power": (
        "It is far away by 10",
        "It is far away by 10\u207b\u2076 metres",
    ),
    "a number cut at a space for thousands": ("The town held 1", "The town held 1\u00a0500 people"),
    "the end of a number with such a space": (
        "500 people were in the town", "1\u00a0500 people were in the town",
    ),
    "a part of a hundred": ("The share of it was 5", "The share of it was 5% that year"),
    "a year restored with a space for it": (
        "at Madrid, 05 was the year",
        "He was at Madrid,[16]05 was the year",
    ),
    "more than, line after line": (
        "The end\n100 people died",
        "The end\n>100 people died\n>200 were hurt",
    ),
    "a year in the old style with two digits": (
        "in January 1648 by him alone",
        "in January 1648[49] by him alone",
    ),
    "two dashes before a number": (
        "The low was -5 degrees that day",
        "The low was --5 degrees that day",
    ),
    "a year in the old style at the end of ten": (
        "in January 1609 by him alone",
        "in January 1609[10] by him alone",
    ),
    "a number that goes on in a link": (
        "He wrote 125 plays in all",
        "He wrote 12[5](/b) plays in all",
    ),
    "a number that begins in a link": (
        "He wrote 125 plays in all",
        "He wrote [12](/a)5 plays in all",
    ),
    "a product of three": ("The answer was 345 all along", "The answer was 3*4*5 all along"),
    "a star in one part and a star in the next": (
        "It was dear to him in town",
        "He said *so.\n\nIt was dear* to him in town",
    ),
    "a decimal between two stars": (
        "The dose is 2.5 grams a day",
        "The dose is 2*.5 grams a day*",
    ),
    "two names with a line in them": (
        "the words snakecase and othernames",
        "the words snake_case and other_names",
    ),
    "a name with two lines in it": ("the word snakecase is long", "the word snake__case is long"),
    "two stars that stand alone": ("It was in Madrid in Spain", "It was in Madrid ** in Spain"),
    "a word with a star": ("The Act was passed in town", "The Act* was passed in town"),
    "a part of a hundred after a space": (
        "The share of it was 5",
        "The share of it was 5 % that year",
    ),
    "a number cut from its half": ("It is far away by 2", "It is far away by 2 \u00bd miles"),
    "a number cut from its written half": ("It is far away by 2", "It is far away by 2 1/2 miles"),
    "a number cut from its old decimal": (
        "It is far away by 2",
        "It is far away by 2\u00b75 miles",
    ),
    "the end of an old decimal": ("5 miles away from here", "It is 2\u00b75 miles away from here"),
    "a number cut from its fraction": ("It is far away by 1", "It is far away by 1\u20442 miles"),
    "the end of a fraction": ("2 miles away from here", "It is 1\u20442 miles away from here"),
    "words struck out by a tag with a date": (
        "It came out in Madrid in 1615",
        "<del datetime=\"2020-01-01\">It came out in Madrid in 1615.</del> It did not.",
    ),
    "words struck out with italics in them": (
        "It came out in Madrid in 1615",
        "<s>In truth <i>it</i> did. It came out in Madrid in 1615.</s> It did not.",
    ),
    "words struck out by the old tag": (
        "It came out in Madrid in 1615",
        "<strike>It came out in Madrid in 1615.</strike> It did not.",
    ),
    "words struck out with a wave in them": (
        "It came out in Madrid in 1615",
        "~~It came out in Madrid in 1615, or ~1616.~~ It did not.",
    ),
    "two parts struck out": (
        "It came out in Madrid in 1615",
        "~~It came out in Madrid in 1615.\n\nSo they say.~~ It did not.",
    ),
    "a picture's words with a near address": (
        "Canberra is the capital",
        "See ![Canberra is the capital](images/map.png) here",
    ),
    "a picture's words with the picture itself": (
        "Canberra is the capital",
        "See ![Canberra is the capital](data:image/gif;base64,R0lGODlhAQABAAAAACw=) here",
    ),
    "a picture's words, and many of them": (
        "Canberra is the capital",
        "See ![A map of it. A map of it. A map of it. A map of it. A map of it. A map of it. "
        "A map of it. A map of it. A map of it. A map of it. A map of it. A map of it. A map "
        "of it. A map of it. A map of it. A map of it. A map of it. A map of it. A map of it. "
        "A map of it. A map of it. A map of it. A map of it. A map of it. A map of it. A map "
        "of it. A map of it. A map of it. A map of it. A map of it. A map of it. A map of it. "
        "A map of it. A map of it. A map of it. A map of it. A map of it. A map of it. A map "
        "of it. A map of it. Canberra is the capital](/a.png) here",
    ),
    "half the name of a model": ("It runs on the GTX 1080", "It runs on the GTX 1080Ti card"),
    "a year cut from its millions": (
        "The rocks here date from 1500",
        "The rocks here date from 1500Ma or so",
    ),
    "a number cut from a short billion": ("The city spent 1500", "The city spent 1500Bn pounds"),
    "a number cut from its speed": ("The line carries 1500", "The line carries 1500Mbps at best"),
    "a number cut from its small unit": ("The wave is about 1500", "The wave is about 1500Nm long"),
    "a number cut from its pressure": (
        "The tank holds about 1500",
        "The tank holds about 1500Pa or so",
    ),
    "a vitamin with a link in its name": (
        "Vitamin B is found in meat",
        "Vitamin B[12](/wiki/Vitamin_B12#Sources) is found in meat",
    ),
    "a verse with a link of its own": (
        "as it is told in John 3: and after",
        "as it is told in John 3:[16](#v16) and after",
    ),
    "a linked number after a space": (
        "There were men on board that day",
        "There were [12](#fleet) men on board that day",
    ),
    "a number cut from at most and a space": (
        "100 people died that day",
        "The toll: \u2264 100 people died that day",
    ),
    "a number cut from more than and a space": (
        "100 people died that day",
        "The toll: &gt; 100 people died that day",
    ),
    "a number cut from less than and a space": (
        "100 people died that day",
        "The toll: &lt; 100 people died that day",
    ),
    "a number cut from about and a space": (
        "100 people died that day",
        "The toll: ~ 100 people died that day",
    ),
    "a number cut from nearly and a space": (
        "100 people died that day",
        "The toll: \u2248 100 people died that day",
    ),
    "a number cut from less than": (
        "100 people died that day",
        "The toll: &lt;100 people died that day",
    ),
    "a number cut from its small minus": (
        "6 metres away from here",
        "It is 10\u207b6 metres away from here",
    ),
    "a number cut from its power sign": (
        "6 metres away from here",
        "It is 10^6 metres away from here",
    ),
    "a number cut from its minus and a space": (
        "5 degrees at noon that day",
        "It was \u2212\u00a05 degrees at noon that day",
    ),
    "a number cut from its plus": ("5 was the gain that was seen", "+5 was the gain that was seen"),
    "the end of a number with a plain space": (
        "500 people were in the town",
        "1 500 people were in the town",
    ),
    "the start of a number with a plain space": (
        "The people in the town were 1",
        "The people in the town were 1 500 in all",
    ),
    "the end of a number with a thin space": (
        "500 people were in the town",
        "1\u2009500 people were in the town",
    ),
    "the start of a number with a thin space": (
        "The people in the town were 1",
        "The people in the town were 1\u2009500 in all",
    ),
    "a number cut from its million": ("The bridge cost $5", "The bridge cost $5 million in all"),
    "a number cut from its per cent": (
        "The share of it was 5",
        "The share of it was 5 percent that year",
    ),
    "a million cut from its number": (
        "million people died that day",
        "5 million people died that day",
    ),
    "a number cut from its third": ("It is far away by 2", "It is far away by 2 \u2153 miles"),
    "a number cut from its times": (
        "The sun is far off by 1.5",
        "The sun is far off by 1.5\u00d710\u2078 km",
    ),
    "a number cut from its times and a space": (
        "The sun is far off by 1.5",
        "The sun is far off by 1.5 \u00d7 10\u2078 km",
    ),
    "a number cut from a plus behind it": (
        "The house was sold for 500",
        "The house was sold for 500+ pounds",
    ),
    "a number cut from the number below it": (
        "The name of it is H2",
        "The name of it is H2<sub>4</sub> or so",
    ),
    "a long dash for a minus sign": (
        "It was cold -5 degrees at noon",
        "It was cold \u20145 degrees at noon",
    ),
    "a minus sign for a long dash": (
        "It was cold \u20145 degrees at noon",
        "It was cold -5 degrees at noon",
    ),
    "a debt without its minus sign": (
        "The sum was $5 in all that day",
        "The sum was -$5 in all that day",
    ),
    "a debt with a dash for its minus sign": (
        "The sum was -$5 in all that day",
        "The sum was - $5 in all that day",
    ),
    "a word glued to a number in thousands": (
        "The city spent 1,500",
        "The city spent 1,500The end",
    ),
    "a word glued to a decimal": ("The city spent 1.500", "The city spent 1.500The end"),
    "a number that goes on over a note after a comma": (
        "The answer was 12,5 all along",
        "The answer was 12[[3]](#cite_note-3),5 all along",
    ),
    "a number that goes on over a note after a colon": (
        "The answer was 12:5 all along",
        "The answer was 12[[3]](#cite_note-3):5 all along",
    ),
    "a number that goes on over a note after a stroke": (
        "The answer was 12/5 all along",
        "The answer was 12[[3]](#cite_note-3)/5 all along",
    ),
    "the end of a product": ("4 metres wide it was", "3\u00d74 metres wide it was"),
    "the end of a product with spaces": ("4 metres wide it was", "3 \u00d7 4 metres wide it was"),
    "a number in two brackets after a space": (
        "There were men on board that day", "There were [[12](/x)] men on board that day",
    ),
    "a linked number after a space, with a note's address": (
        "There were men on board that day", "There were [12](#note-12) men on board that day",
    ),
    "words struck out up to a space": (
        "It came out in Madrid in 1615.",
        "~~It came out in Madrid in 1615. ~~It came out in Madrid in 1605.",
    ),
    "words struck out up to two spaces": (
        "It came out in Madrid in 1615.",
        "~~It came out in Madrid in 1615. ~~ It came out in Madrid in 1605.",
    ),
    "words struck out up to a line": (
        "It came out in Madrid in 1615.",
        "~~It came out in Madrid in 1615.\n~~\nIt came out in Madrid in 1605.",
    ),
    "words struck out after a space": (
        "It came out in Madrid in 1615.",
        "~~ It came out in Madrid in 1615.~~ It came out in Madrid in 1605.",
    ),
    "two parts struck out by a tag": (
        "It came out in Madrid in 1615.",
        "<del>It came out in Madrid in 1615.\n\nSo they say.</del> It came out in Madrid in "
        "1605.",
    ),
    "a picture's words with a space in its address": (
        "Canberra is the capital",
        "See ![Canberra is the capital](images/map of canberra.png) here",
    ),
    "a picture's words with quotation marks in its title": (
        "Canberra is the capital",
        "See ![Canberra is the capital](/a.png \"The \"best\" map\") here",
    ),
    "a price cut from its minus sign": (
        "$5 million was the result for the year",
        "Net income: \u2212$5 million was the result for the year",
    ),
    "a number cut from a price and its minus sign": (
        "5 million was the result for the year",
        "Net income: \u2212$5 million was the result for the year",
    ),
    "a price cut from about and a space": (
        "$5 million was the result for the year",
        "Net income: ~ $5 million was the result for the year",
    ),
    "a number cut from thousand": (
        "The bridge cost the city $5",
        "The bridge cost the city $5 thousand in all",
    ),
    "a number cut from Hundred": (
        "The bridge cost the city $5",
        "The bridge cost the city $5 Hundred in all",
    ),
    "a number cut from dozen": (
        "The bridge cost the city $5",
        "The bridge cost the city $5 dozen in all",
    ),
    "a number cut from per cent": (
        "The bridge cost the city $5",
        "The bridge cost the city $5 per cent in all",
    ),
    "a number cut from crore": (
        "The bridge cost the city $5",
        "The bridge cost the city $5 crore in all",
    ),
    "a number cut from bn": (
        "The bridge cost the city $5",
        "The bridge cost the city $5 bn in all",
    ),
    "a minus sign after a long dash": (
        "The low that night\u20145 degrees\u2014was a record",
        "The low that night\u2014\u22125 degrees\u2014was a record",
    ),
    "a hyphen for a minus sign after a long dash": (
        "The low that night\u20145 degrees\u2014was a record",
        "The low that night\u2014-5 degrees\u2014was a record",
    ),
    "a number cut from its thousandths": (
        "The share of it was 5",
        "The share of it was 5\u2030 that year",
    ),
    "a number cut from its degrees": (
        "The low of it was 5",
        "The low of it was 5\u00b0 that night",
    ),
    "a number cut from its small plus": (
        "The charge of it was 2",
        "The charge of it was 2\u207a in all",
    ),
    "the end of a number of five": (
        "500 people were in the town",
        "12 500 people were in the town",
    ),
    "the start of a number of five": (
        "The people in the town were 12",
        "The people in the town were 12 500 in all",
    ),
    "a number cut from its charge": (
        "The tank holds about 1500",
        "The tank holds about 1500Ah or so",
    ),
    "a linked number that goes to another": (
        "It was printed in Greek. It sold", "It was printed in Greek.[2](#v12) It sold",
    ),
    "words struck out below a row of waves": (
        "The library opened its doors in 1911.",
        "Spring news\n\n~~~\n\nA word of thanks to all.\n\n~~The library opened its doors in "
        "1911.~~ The library opened its doors in 1908.",
    ),
    "a picture's words with a bracket left open in its title": (
        "Canberra is the capital",
        "See ![Canberra is the capital](/a.png \"The map (part 1\") here",
    ),
    "a picture's words with its title on the next line": (
        "Canberra is the capital",
        "See ![Canberra is the capital](/a.png\n\"The map\") here",
    ),
    "a note taken for a decimal": (
        "He wrote as many as 3.5 It was so",
        "He wrote as many as 3.[5](#fn5) It was so",
    ),
    "a linked number behind a number": (
        "The ship carried 125 men",
        "The ship carried 12[5](#B5) men",
    ),
    "a linked number before a number": (
        "The ship carried 125 men",
        "The ship carried [12](#B12)5 men",
    ),
    "a note's number joined to a decimal point, copied without brackets": (
        "He wrote as many as 3:5 It was so",
        "He wrote as many as 3:[5](#fn5) It was so",
    ),
    "a number with brackets round its end": (
        "There were 12[5] men on board",
        "There were 125 men on board",
    ),
    "a number in brackets that begins a longer one": (
        "The men on board were [12]",
        "The men on board were 12,000 in all",
    ),
    "a number in brackets that ends a longer one": (
        "[12] men were on board that day",
        "112 men were on board that day",
    ),
    "a note's number joined to a comma": (
        "He wrote as many as 12,5 It was so", "He wrote as many as 12,[5](#fn5) It was so",
    ),
    "words with a wave and a blank line, struck out": (
        "It came out in about 1615.",
        "~~It came out in about 1615.\n\nOr in ~1616.~~ So they say.",
    ),
    "a linked number in a bracket before a number": (
        "The men on board (125 in all) were glad",
        "The men on board ([12](#B12)5 in all) were glad",
    ),
    "a year with a bracket round its first part": (
        "It was said: 1605 was the year of it",
        "It was said: [160]5 was the year of it",
    ),
    "the second of two parts struck out side by side": (
        "It sold well in every town.",
        "~~It came out in Madrid in 1615.~~~~It sold well in every town.~~ It came out in "
        "Madrid in 1605.",
    ),
    "the third of three parts struck out side by side": (
        "It sold well in every town.",
        "~~In~~~~*Don Quixote*~~~~It sold well in every town.~~ It came out in Madrid in "
        "1605.",
    ),
    "a part struck out beside another, and a third further on": (
        "It came out in Madrid in 1615.",
        "~~It sold well in every town.~~~~It came out in Madrid in 1615.~~, It came out in "
        "Madrid in 1605. It was ~~never~~ often read.",
    ),
    "a number cut from crores": (
        "The film took in about 5",
        "The film took in about 5 crores in its first week",
    ),
    "a number cut from millions": (
        "The film took in about 5",
        "The film took in about 5 millions in its first week",
    ),
    "a number cut from thousands": (
        "The film took in about 5",
        "The film took in about 5 thousands in its first week",
    ),
    "a number cut from percentage points": (
        "The film took in about 5",
        "The film took in about 5 percentage points in its first week",
    ),
    "the second of two parts struck out, the first up to a space": (
        "It came out in Madrid in 1615.",
        "~~It sold well in every town. ~~~~It came out in Madrid in 1615.~~ It came out in "
        "Madrid in 1605.",
    ),
    "words struck out": (
        "It came out in Madrid in 1615", "~~It came out in Madrid in 1615.~~ It came out in 1605.",
    ),
    "many words struck out": (
        "It came out in Madrid in 1615",
        "~~" + "He said so. " * 60 + "It came out in Madrid in 1615.~~ It did not.",
    ),
    "words struck out by a tag": (
        "It came out in Madrid in 1615", "<del>It came out in Madrid in 1615.</del> It did not.",
    ),
    "words that describe a picture": (
        "Canberra is the capital", "See ![Canberra is the capital](https://x.example/a.png) here",
    ),
    "at most": ("100 people came that day", "\u2264100 people came that day"),
    "at least": ("100 people came that day", "\u2265100 people came that day"),
    "about": ("100 people came that day", "~100 people came that day"),
    "nearly": ("100 people came that day", "\u2248100 people came that day"),
    "more or less": ("100 people came that day", "\u00b1100 people came that day"),
    "a letter that is no letter": ("the seat\0of government", "the seat - of government"),
    "another letter that is no letter": ("in 1813\1The first edition", "in 1813The first edition"),
}  # fmt: skip


@pytest.mark.parametrize("name", NOT_AS_READ)
def test_a_passage_is_refused_when_a_reader_would_see_the_difference(name):
    copy, text = NOT_AS_READ[name]
    assert looked_for(copy, text) is None


@pytest.mark.parametrize(
    ("passage", "printed"),
    [
        # Cut inside a bracket that is no link, so nothing goes back before its first word.
        (
            '** He read it to them, "...Marcellus" [*Aen*. ',
            ' He read it to them, "...Marcellus" Aen. ',
        ),
        ("*He* read [in Greek", "He read in Greek"),
        # Half of a pair of stars or lines, left at the edge by the cut.
        ("** Much later he read it", " Much later he read it"),
        ("He read it. **", "He read it. "),
        ("__ Much later he read it", " Much later he read it"),
        # One alone, with a space on both sides, is never half of a pair.
        ("force = mass * ", "force = mass * "),
        ("signed by Smith * ", "signed by Smith * "),
        ("\n* one of them", "\n* one of them"),
        ("\n** Much later he read it", " Much later he read it"),
        ("He read it. **\n", "He read it. "),
        # Beside a number they may mean something, as in "2 ** 3".
        ("it is 2 **", "it is 2 **"),
        ("** 3 is eight", "** 3 is eight"),
        ("it was rated 5 *", "it was rated 5 *"),
        ("* 3 is fifteen", "* 3 is fifteen"),
        # Cut inside a link at both ends.
        ("epublic](/wiki/Republic) and the [Me", "epublic and the Me"),
        ("in January 1648[9] by him", "in January 1648[9] by him"),
        ("a 5* hotel in town", "a 5* hotel in town"),
        ("There were [12", "There were [12"),
        ("It is ~~1615~~ 1605 in all", "It is [struck out] 1605 in all"),
        ("carried 12[5](#x) men", "carried 12 5 men"),
        ("wrote [12](/a)[5](/b) plays", "wrote 12 5 plays"),
        ("printed in 1605.[[disputed]](/d)", "printed in 1605.[disputed]"),
        ("people worldwide ([1](#B1)).", "people worldwide (1)."),
        ("There were [[12](/x)] men.", "There were [12] men."),
        ("see ![A map](/m.png) here", "see [picture] here"),
        ("Canberra** is the capital", "Canberra is the capital"),
        ("Canberra* is the capital", "Canberra is the capital"),
        ("the word snake_case is long", "the word snake_case is long"),
        ("in 1908** it was the capital", "in 1908 it was the capital"),
    ],
)
def test_a_passage_is_printed_with_all_that_a_reader_sees(passage, printed):
    assert reading.words_of(passage) == printed


def test_a_passage_with_marks_in_it_is_kept_whole_and_printed_as_read(chamber):
    text = "**Canberra** is chosen as [Australia](https://a.example/b)\u2019s national capital."
    page = CAPITAL | {"text": f"Seat of Government Act 1908\n\n{text}\n"}
    finding = one_finding(chamber, retells(page, f"\nPASSAGE: {CHOSEN}\nVERDICT: CONTRADICTED"))
    assert finding["verdict"] == "contradicted"
    [witness] = finding["witnesses"]
    assert (witness["check"], witness["words"]) == ("quoted", text.removeprefix("**"))
    assert page["text"][witness["start"] : witness["end"]] == witness["words"]
    code, printed = cbc("findings", FOUND)
    assert code == 0
    assert f'"{CHOSEN}"' in flat(printed)


@pytest.mark.parametrize(
    ("copy", "text", "kept"),
    [
        ("chosen as the capital in 1908", "Canberra is [first chosen](/a) as the capital in 1908.",
         "chosen](/a) as the capital in 1908"),
        ("Canberra is first chosen", "Canberra is [first chosen in 1908](/a) as the capital.",
         "Canberra is [first chosen"),
        ("chosen in 1908 as the first capital",
         "It is [chosen in](/a) 1908 as the [first capital](/b).",
         "[chosen in](/a) 1908 as the [first capital](/b)"),
        ("chosen in 1908 as the first",
         "It is [now chosen in](/a) 1908 as the [first capital](/b).",
         "chosen in](/a) 1908 as the [first"),
        ("chosen in 1908 as the first", "It is [now chosen in 1908 as the first capital](/b).",
         "chosen in 1908 as the first"),
    ],
    ids=["begins in one", "ends in one", "holds two whole", "from one to another", "inside one"],
)  # fmt: skip
def test_a_passage_that_begins_or_ends_inside_a_link_is_printed_as_read(chamber, copy, text, kept):
    page = CAPITAL | {"text": text}
    finding = one_finding(chamber, retells(page, f"\nPASSAGE: {copy}\nVERDICT: CONTRADICTED"))
    [witness] = finding["witnesses"]
    assert (witness["check"], witness["words"]) == ("quoted", kept)
    assert f'"{copy}"' in flat(cbc("findings", FOUND)[1])


@pytest.mark.parametrize(
    "text",
    [
        "[a](" + " " * 100_000, "[a](/b" + " " * 100_000, "[a](" * 30_000, "[a](/b \"" * 20_000,
        "[" * 100_000, "[" + ("[" + "b" * 398 + "]") * 399, "*" * 100_000, "> " * 50_000,
        "\\" * 100_000, "&" + "a" * 100_000, "~~a " * 30_000, "<del>" * 20_000, "*a " * 40_000,
        "a* " * 40_000, "**a *b " * 20_000, "[1]" * 40_000, "_a" * 50_000,
        "[a](/b \"\\\" " * 20_000, "![a](b \"\\\" " * 20_000, "![a" * 40_000,
        "![[a]" * 25_000, "![a](b" * 20_000, "<s><del a><strike>" * 7_000, "[[1](/b" * 17_000,
    ],
    ids=["spaces", "spaces after it", "no address", "no end", "brackets", "nested", "stars",
         "quoted", "escapes", "a code", "struck out", "struck out by a tag", "stars that begin",
         "stars that end", "stars of two kinds", "notes", "lines", "titles", "titles of pictures",
         "pictures", "pictures with brackets", "pictures with no end", "three tags", "boxes"],
)  # fmt: skip
def test_no_page_makes_the_search_slow(text):
    began = time.monotonic()
    assert looked_for("a passage that is not there", text) is None
    assert time.monotonic() - began < 5


@pytest.mark.parametrize(
    ("copy", "text"),
    [
        ("Chapter I. The Whale - - - - - - - - page 12",
         "Chapter I. The Whale\n" + "-" * 80 + "\n\nChapter I. The Whale - - - - - - - - page 1"),
        ("\u2014 \u2014 \u2014 \u2014 \u2014 \u2014 and so he went away", "-" * 100_000),
        ("the Whale - - and so he went", "the Whale " + "-" * 100_000),
        ("the Whale - - and so he went", "the Whale " + "- " * 50_000),
        ("the Whale - and so he went", "the Whale" + " " * 100_000),
        ("- - - - and so he went away", "- " * 50_000),
    ],
    ids=["a rule of dashes", "only dashes", "two dashes", "dashes and spaces", "spaces", "a row"],
)  # fmt: skip
def test_no_copy_with_dashes_makes_the_search_slow(copy, text):
    began = time.monotonic()
    assert looked_for(copy, text) is None
    assert time.monotonic() - began < 5


def test_a_passage_is_twelve_letters_as_read(chamber):
    line = "PASSAGE: [the Act](https://parliament.example/seat-of-government)"
    page = CAPITAL | {"text": "See [the Act](https://parliament.example/seat-of-government)."}
    finding = one_finding(chamber, retells(page, f"\n{line}\nVERDICT: CONTRADICTED"))
    assert (finding["verdict"], finding["witnesses"]) == ("unsettled", [])


def test_a_passage_cited_with_its_marks_and_copied_without_is_one_witness(chamber):
    text = "Canberra is [chosen](/act) as Australia\u2019s national capital."
    lines = f"\nPASSAGE: {CHOSEN}\nVERDICT: CONTRADICTED"
    page = CAPITAL | {"text": text}
    finding = one_finding(chamber, retells(page, lines, cites(page, text)))
    assert [witness["check"] for witness in finding["witnesses"]] == ["exact"]


def test_a_passage_cited_and_copied_with_the_letter_of_its_note_is_one_witness(chamber):
    text = "Canberra was chosen[[a]](#cite_note-a) as Australia's national capital."
    lines = "\nPASSAGE: Canberra was chosen[a] as Australia's national capital.\n"
    page = CAPITAL | {"text": text}
    finding = one_finding(
        chamber, retells(page, lines + "VERDICT: CONTRADICTED", cites(page, text))
    )
    assert [witness["check"] for witness in finding["witnesses"]] == ["exact"]


def test_a_doubt_behind_a_passage_is_kept_though_the_passage_was_cited_without_it(chamber):
    said = "Canberra was chosen as Australia's national capital."
    page = CAPITAL | {"text": said + "[[disputed]](/d) It is so."}
    lines = f"\nPASSAGE: {said}\nVERDICT: CONTRADICTED"
    finding = one_finding(chamber, retells(page, lines, cites(page, said)))
    kept = [(witness["check"], witness["words"]) for witness in finding["witnesses"]]
    assert kept == [("exact", said), ("quoted", said + "[[disputed]](/d)")]


def test_a_passage_cited_and_copied_up_to_the_same_half_word_is_one_witness(chamber):
    page = CAPITAL | {"text": "Canberra was chosen as Australia's national capital."}
    said = "Canberra was chosen as Australia's nat"
    lines = f"\nPASSAGE: {said}\nVERDICT: CONTRADICTED"
    finding = one_finding(chamber, retells(page, lines, cites(page, said)))
    assert [witness["check"] for witness in finding["witnesses"]] == ["exact"]


def test_a_doubt_that_was_cited_with_its_passage_is_one_witness(chamber):
    said = "Canberra was chosen as Australia's national capital.[[disputed]](/d)"
    page = CAPITAL | {"text": said + " It is so."}
    lines = "\nPASSAGE: Canberra was chosen as Australia's national capital.\n"
    finding = one_finding(
        chamber, retells(page, lines + "VERDICT: CONTRADICTED", cites(page, said))
    )
    assert [witness["check"] for witness in finding["witnesses"]] == ["exact"]


def test_quotes_and_brackets_inside_a_passage_are_read_as_they_stand(chamber):
    line = 'PASSAGE: The Act calls it "the seat of government" (section 3).'
    finding = one_finding(chamber, retells(CAPITAL, f"\n{line}\nVERDICT: CONTRADICTED"))
    [witness] = finding["witnesses"]
    assert witness["words"] == ("The Act calls it \u201cthe seat of government\u201d (section 3).")


def test_a_passage_copied_from_a_search_result_carries_no_verdict(chamber):
    # The clerk copied the words of a page it was shown in a search and never opened.
    lines = f"\nPASSAGE: {BEST_OF_TIMES}\nVERDICT: CONTRADICTED"
    before = search("the first line", CITIES, number=2)
    finding = one_finding(chamber, retells(CAPITAL, lines, before=before))
    assert finding["verdict"] == "unsettled"


def test_a_passage_both_cited_and_copied_out_is_one_witness(chamber):
    lines = "\nPASSAGE: chosen as Australia\u2019s national capital\nVERDICT: CONTRADICTED"
    finding = one_finding(chamber, retells(CAPITAL, lines, cites(CAPITAL, CHOSEN)))
    [witness] = finding["witnesses"]
    assert (witness["check"], witness["words"]) == ("exact", CHOSEN)


def test_a_second_passage_copied_out_is_kept_beside_the_one_cited(chamber):
    lines = "\nPASSAGE: Over 60 sites were considered\nVERDICT: CONTRADICTED"
    finding = one_finding(chamber, retells(CAPITAL, lines, cites(CAPITAL, CHOSEN)))
    assert [witness["check"] for witness in finding["witnesses"]] == ["exact", "quoted"]


def test_only_the_last_passage_line_is_read(chamber):
    lines = f"\nPASSAGE: Over 60 sites were considered\nPASSAGE: {CHOSEN}\nVERDICT: CONTRADICTED"
    finding = one_finding(chamber, retells(CAPITAL, lines))
    assert [witness["words"] for witness in finding["witnesses"]] == [CHOSEN]


def test_a_copied_passage_is_looked_for_last_on_a_page_of_this_project(chamber):
    ours = CAPITAL | {"url": "https://ogobidike.github.io/cbc/"}
    lines = said(f"PASSAGE: {CHOSEN}\nVERDICT: CONTRADICTED")
    alone = one_finding(chamber, blocks(*opened(ours), lines, usage=used()))
    assert alone["verdict"] == "unsettled"
    assert "this project's own pages" in alone["why"]
    Path(FOUND).unlink()
    both = blocks(*opened(ours), *opened(CAPITAL, 2), lines, usage=used(pages=2))
    finding = one_finding(chamber, both)
    assert (finding["verdict"], finding["witnesses"][0]["page"]) == ("contradicted", 1)


def test_a_passage_cited_on_a_page_of_this_project_is_still_looked_for_elsewhere(chamber):
    ours = CAPITAL | {"url": "https://ogobidike.github.io/cbc/"}
    report = said("It was Canberra.", cites(ours, CHOSEN))
    lines = said(f"\nPASSAGE: {CHOSEN}\nVERDICT: CONTRADICTED")
    lookup = blocks(*opened(ours), *opened(CAPITAL, 2), report, lines, usage=used(pages=2))
    finding = one_finding(chamber, lookup)
    assert finding["verdict"] == "contradicted"
    places = [(witness["check"], witness["page"]) for witness in finding["witnesses"]]
    assert places == [("exact", 0), ("quoted", 1)]


def test_a_copied_passage_changed_in_the_file_does_not_hold(chamber):
    one_finding(chamber, retells(CAPITAL, f"\nPASSAGE: {CHOSEN}\nVERDICT: CONTRADICTED"))
    sheet = findings.load(FOUND)
    witness = sheet["claims"][0]["finding"]["witnesses"][0]
    witness["words"] = witness["words"].replace("Canberra", "Kanberra")
    findings.save(sheet, FOUND)
    code, printed = cbc("findings", FOUND)
    assert code == 1
    assert "its words do not stand at that place on its page" in flat(printed)


def test_the_clerk_is_told_the_form_the_code_reads(chamber):
    api = chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    assert cbc("clerk", RECORD)[0] == 0
    told = api.requests[1]["body"]["system"]
    text = flat(told if isinstance(told, str) else told[0]["text"])
    assert "PASSAGE: the passage that settles the claim VERDICT: SUPPORTED" in text
    assert "copied word for word" in text
    assert "a few that stand together when one is very short or not enough" in text
    assert "an address you make up yourself is refused" in text
    # The form it is shown is one the code reads: the last lines of the instructions, filled in.
    form = text[text.index("PASSAGE: the passage that") :].split(" or VERDICT")[0]
    form = form.replace("the passage that settles the claim", CHOSEN)
    ended = form.replace(" VERDICT", "\nVERDICT")
    Path(FOUND).unlink()
    finding = one_finding(chamber, retells(CAPITAL, "\n" + ended))
    assert (finding["verdict"], finding["witnesses"][0]["words"]) == ("supported", CHOSEN)


# --- Pages that carry no verdict --------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/OGobidike/The-CBC-ChatBotCongress",
        "https://ogobidike.github.io/cbc/",
        "https://raw.githubusercontent.com/OGobidike/x/main/README.md",
        "https://api.github.com/repos/OGobidike/The-CBC-ChatBotCongress/contents/README.md",
        "https://cdn.jsdelivr.net/gh/ogobidike/The-CBC-ChatBotCongress/README.md",
    ],
)
def test_a_page_of_this_project_is_no_witness(chamber, url):
    page = EXPECTATIONS | {"url": url}
    finding = one_finding(chamber, finds(page, "By Charles Dickens", "SUPPORTED"))
    assert finding["verdict"] == "unsettled"
    assert "this project's own pages" in finding["why"]
    # The passage is in the file, but the screen never shows it as if it settled something.
    printed = cbc("findings", FOUND)[1]
    assert finding["witnesses"][0]["words"] == "By Charles Dickens"
    assert "By Charles Dickens" not in printed and "On the page" not in printed


def test_a_pdf_cannot_be_checked_so_it_carries_no_verdict(chamber):
    pdf = {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}
    page = CITIES | {"source": pdf}
    citation = {
        "type": "page_location",
        "cited_text": BEST_OF_TIMES,
        "document_index": 0,
        "document_title": page["title"],
        "start_page_number": 1,
        "end_page_number": 2,
    }
    finding = one_finding(
        chamber,
        blocks(*opened(page), said("So.", citation), said("\nVERDICT: SUPPORTED"), usage=used()),
    )
    assert finding["verdict"] == "unsettled"
    assert finding["pages"][0]["characters"] is None


@pytest.mark.parametrize(
    "later", [opened(EXPECTATIONS, 2), search("Pip", EXPECTATIONS)], ids=["a page", "a search"]
)
def test_only_what_the_report_cites_is_a_witness(chamber, later):
    # A passage cited before the last page or search came back is not part of the report.
    finding = one_finding(
        chamber,
        blocks(
            *opened(CITIES), said("A first look.", cites(CITIES, BEST_OF_TIMES)),
            *later, said("I rule.\nVERDICT: CONTRADICTED"), usage=used(pages=2),
        ),
    )  # fmt: skip
    assert finding["witnesses"] == []
    assert finding["report"] == "I rule."
    assert finding["verdict"] == "unsettled"


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        (refusal(), "Claude declined to look this claim up"),
        (blocks(said("I was"), stop_reason="max_tokens"), "ran out of room"),
        (blocks(said("It is so.", cites(CITIES, BEST_OF_TIMES))), "gave no verdict in the form"),
        (settles_nothing(), "no page the clerk opened settled it"),
        (blocks(said("Hm."), stop_reason="model_context_window_exceeded"), "stopped with model_"),
    ],
    ids=["refusal", "max_tokens", "no verdict", "unsettled", "another stop"],
)
def test_a_lookup_that_gives_no_verdict_is_unsettled_and_says_why(chamber, reply, why):
    finding = one_finding(chamber, reply)
    assert finding["verdict"] == "unsettled"
    assert why in finding["why"]


@pytest.mark.parametrize(
    ("text", "verdict"),
    [
        ("It is so.\n\nVERDICT: SUPPORTED", "supported"),
        ("It is so.\n**VERDICT: CONTRADICTED**\n", "contradicted"),
        ("VERDICT: UNSETTLED.", "unsettled"),
        ("VERDICT: SUPPORTED\nBut see also this.", None),
        ("The verdict is supported", None),
        ("VERDICT: SUPPORTED or CONTRADICTED", None),
        ("VERDICT: NOT SUPPORTED", None),
        ("", None),
    ],
)
def test_the_verdict_is_read_only_from_a_last_line_in_the_form_asked(text, verdict):
    assert clerk.read_verdict(text)[0] == verdict


# --- What is sent -----------------------------------------------------------------------------


def test_what_the_clerk_is_sent(chamber):
    api = chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    assert cbc("clerk", RECORD)[0] == 0
    listing, lookup = (request["body"] for request in api.requests)
    for body in (listing, lookup):
        assert body["model"] == "claude-haiku-5-5"
        assert body["output_config"]["effort"] == "high"
        assert "temperature" not in body
    # A fixed form and citations cannot share a request, so each step uses one of them.
    assert listing["output_config"]["format"]["schema"] == clerk.list_schema()
    assert "tools" not in listing
    assert "format" not in lookup["output_config"]
    searching, fetching = lookup["tools"]
    assert searching["max_uses"] == clerk.SEARCHES
    assert fetching["max_uses"] == clerk.PAGES
    assert fetching["citations"] == {"enabled": True}
    # Called directly, never from code, so every page comes back whole.
    assert searching["allowed_callers"] == fetching["allowed_callers"] == ["direct"]
    asked = lookup["messages"][0]["content"]
    assert FALSE_CITATION[3] in asked
    assert PLANTED in asked


def test_no_speech_says_whose_it_is(chamber, personas):
    # A speaker may still name another, and those words are sent as they were spoken.
    record = a_sitting(personas, SPEECHES | {4: "Cicero is wrong about the first line."})
    save(record, "sittings/named.json")
    api = chamber(listed())
    assert cbc("clerk", "sittings/named.json")[0] == 0
    sent = api.requests[0]["body"]["messages"][0]["content"]
    assert "Speech 4\n1. Cicero is wrong about the first line." in sent
    assert sent.count("Cicero") == 1

    api = chamber(listed())
    code, printed = cbc("clerk", RECORD)
    assert code == 0
    assert "0 claims of fact" in printed
    sent = json.dumps(api.requests[0]["body"])
    assert "Speech 2" in sent and PLANTED in sent
    assert not any(name in sent for name in ("Broad", "Cicero", "Omnibus"))


def test_the_record_and_the_judge_know_nothing_of_the_clerk(chamber):
    before = Path(RECORD).read_bytes()
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    assert cbc("clerk", RECORD)[0] == 0
    assert Path(RECORD).read_bytes() == before
    source = Path(clerk.__file__).with_name("judge.py").read_text(encoding="utf-8")
    assert "clerk" not in source and "findings" not in source


# --- The list of claims -------------------------------------------------------------------------


def test_the_claims_are_put_in_the_order_they_were_spoken(chamber, personas):
    text = json.dumps(
        {
            "claims": [
                {"speech": n, "first_sentence": first, "last_sentence": last, "claim": claim}
                for n, first, last, claim in (TRUE_CLAIM, FALSE_CITATION)
            ]
        }
    )
    claims = clerk.read_list(text, a_sitting(personas))
    assert [(claim["n"], claim["speech"], claim["seat"]) for claim in claims] == [
        (1, 2, "Cicero"),
        (2, 3, "Omnibus"),
    ]


BAD_LISTS = {
    "a speech that is not there": listed((10, 1, 1, "x")),
    "speech 0": listed((0, 1, 1, "x")),
    "a sentence that is not there": listed((2, 3, 4, "x")),
    "sentence 0": listed((2, 0, 1, "x")),
    "backwards": listed((2, 2, 1, "x")),
    "an empty claim": listed((2, 2, 2, " ")),
    "not a number": listed((2, True, 1, "x")),
    "not JSON": blocks(said("Here are the claims.")),
    "cut short": blocks(said('{"claims": ['), stop_reason="max_tokens"),
    "whole, but the reply ran out of room": listed(TRUE_CLAIM) | {"stop_reason": "max_tokens"},
    "no text": blocks(),
}


@pytest.mark.parametrize("bad", BAD_LISTS.values(), ids=BAD_LISTS)
def test_a_list_that_does_not_fit_the_record_is_asked_for_once_more(chamber, bad):
    api = chamber(bad, listed(FALSE_CITATION), settles_nothing())
    code, printed = cbc("clerk", RECORD)
    assert code == 0, printed
    # A list gets more room than a lookup, on both tries.
    room = [request["body"]["max_tokens"] for request in api.requests]
    assert room == [clerk.LIST_MAX_TOKENS] * 2 + [clerk.CLERK_MAX_TOKENS]
    # The request that gave no list was paid for, so it is kept and counted.
    assert len(findings.load(FOUND)["listing"]) == 2


@pytest.mark.parametrize(
    ("script", "requests"),
    [([BAD_LISTS["backwards"]] * 2, 2), ([listed(TRUE_CLAIM) | {"stop_reason": "refusal"}], 1)],
    ids=["two bad lists", "a refusal"],
)
def test_with_no_list_the_clerk_stops_and_writes_nothing(chamber, script, requests):
    api = chamber(*script)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert len(api.requests) == requests
    assert "The claims could not be listed" in printed
    assert "The first list it gave" not in printed  # both are told in that one sentence
    assert "This run wrote no findings file." in printed
    # Every reply was paid for, whether or not a list came of it.
    one = estimate_cost("claude-haiku-5-5", USAGE)
    assert f"cost about {dollars(requests * one)}." in flat(printed)
    assert list(Path("findings").iterdir()) == []


@pytest.mark.parametrize(
    ("script", "said_so"),
    [([BAD_LISTS["backwards"], dropped()], True), ([dropped()], False)],
    ids=["after a bad list", "at once"],
)
def test_a_false_start_after_a_bad_list_says_that_there_was_one(chamber, script, said_so):
    # Before an exam's list is saved there is no file, so the screen is all there is to report.
    chamber(*script)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert "The connection to Claude was lost" in printed
    assert "This run wrote no findings file." in printed
    assert ("The first list it gave could not be used." in printed) is said_so


def test_a_reply_that_cannot_be_unpacked_is_a_lost_connection(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION))

    def damaged(*args):
        raise httpx2.DecodingError("incorrect header check")

    monkeypatch.setattr(clerk, "_ask", damaged)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert "The connection to Claude was lost before the reply was whole." in printed
    assert "This run wrote no findings file." in printed


# --- A paused lookup ----------------------------------------------------------------------------


def test_a_paused_lookup_is_sent_back_unchanged_and_carried_on(chamber):
    first = [
        said("Looking."),
        *search("the first line", CITIES, EXPECTATIONS),
        *opened(EXPECTATIONS),
    ]
    api = chamber(
        listed(FALSE_CITATION),
        blocks(*first, stop_reason="pause_turn", usage=used()),
        blocks(
            *opened(CITIES, 2),
            said("Another book.", cites(CITIES, BEST_OF_TIMES, index=1)),
            said("\nVERDICT: CONTRADICTED"),
            usage=used(searches=0),
        ),
    )
    code, printed = cbc("clerk", RECORD)
    assert code == 0, printed
    start, carried_on = api.requests[1]["body"], api.requests[2]["body"]
    assert carried_on["tools"] == start["tools"]
    assert carried_on["messages"][0] == start["messages"][0]
    [_, turn] = carried_on["messages"]
    assert turn["role"] == "assistant"
    kinds = [block["type"] for block in turn["content"]]
    assert kinds == [
        "thinking", "text", "server_tool_use", "web_search_tool_result", "server_tool_use",
        "web_fetch_tool_result",
    ]  # fmt: skip
    assert turn["content"][3]["content"][0]["encrypted_content"] == "sealed"
    assert turn["content"][5]["content"]["content"]["source"]["data"] == EXPECTATIONS["text"]
    # Pages are counted across the whole lookup, so the second page is page 1.
    finding = findings.load(FOUND)["claims"][0]["finding"]
    assert finding["witnesses"][0]["check"] == "exact"
    assert finding["witnesses"][0]["page"] == 1
    assert len(finding["asked"]) == 2


def test_a_lookup_that_never_ends_is_left_unsettled(chamber):
    api = chamber(listed(FALSE_CITATION), then=blocks(said("Hm."), stop_reason="pause_turn"))
    code, _ = cbc("clerk", RECORD)
    assert code == 0
    assert len(api.requests) == 1 + clerk.MOST_REQUESTS
    finding = findings.load(FOUND)["claims"][0]["finding"]
    assert finding["verdict"] == "unsettled"
    assert "still running" in finding["why"]


def test_a_page_that_would_not_open_is_noted(chamber):
    chamber(
        listed(FALSE_CITATION),
        blocks(
            *search("x", error="unavailable"), *opened(CITIES, error="url_not_accessible"),
            said("Nothing opened.\nVERDICT: UNSETTLED"), usage=used(),
        ),
    )  # fmt: skip
    assert cbc("clerk", RECORD)[0] == 0
    finding = findings.load(FOUND)["claims"][0]["finding"]
    assert finding["troubles"] == ["web_search: unavailable", "web_fetch: url_not_accessible"]
    assert (
        "Trouble on the way: web_fetch: url_not_accessible"
        in cbc("findings", FOUND, "--reports")[1]
    )


# --- What it costs, and stopping ------------------------------------------------------------------


def test_the_cost_counts_every_request_and_every_search(chamber):
    chamber(
        listed(FALSE_CITATION),
        blocks(
            said("Hm."),
            stop_reason="pause_turn",
            usage=used(searches=2, cache_read_input_tokens=50_000),
        ),
        finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"),
    )
    code, printed = cbc("clerk", RECORD)
    assert code == 0
    price = PRICES["claude-haiku-5-5"]
    read = 50_000 * price.cache_read / 1_000_000
    one = (
        USAGE["input_tokens"] * price.input
        + USAGE["output_tokens"] * price.output
        + USAGE["cache_creation_input_tokens"] * price.cache_write
    ) / 1_000_000
    # The running cost on the screen is the file's own.
    spent = findings.cost(findings.load(FOUND))
    assert f"contradicted. About {dollars(spent)} so far." in flat(printed)
    assert f"Cost: about {dollars(spent)}, 3 web searches included." in flat(printed)
    assert spent == pytest.approx(3 * one + read + 3 * SEARCH_PRICE)


def test_a_long_prompt_is_priced_at_the_dearer_rate():
    def cost(tokens, model="claude-haiku-5-5"):
        return estimate_cost(model, {"input_tokens": tokens, "output_tokens": 1_000})

    assert cost(100_000) == pytest.approx(0.0105)
    assert cost(100_001) == pytest.approx(0.0525005)
    assert cost(200_000, "claude-opus-5-6") == pytest.approx(0.82)
    cached = {"input_tokens": 1, "cache_read_input_tokens": 100_000}
    assert estimate_cost("claude-haiku-5-5", cached) == pytest.approx(0.0050005)


def test_a_stopped_run_carries_on_to_the_same_file(chamber):
    script = [
        listed(FALSE_CITATION, TRUE_CLAIM),
        finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"),
        finds(EXPECTATIONS, "than Pip", "SUPPORTED"),
    ]
    chamber(*script)
    assert cbc("clerk", RECORD, "--out", "findings/whole.json")[0] == 0

    chamber(*script)
    code, printed = cbc("clerk", RECORD, "--max-cost", "0.01")
    assert code == 0
    assert "Stopped before claim 2: the estimated cost has reached $0.01" in flat(printed)
    assert "The findings so far (1 of 2 claims) are kept in" in flat(printed)
    [command] = [line for line in printed.splitlines() if line.startswith("Carry on with")]
    assert findings.unfinished(findings.load(FOUND)) == 1
    assert "[2] NOT LOOKED UP" in cbc("findings", FOUND)[1]

    chamber(script[2])
    code, printed = cbc(*command.split(": cbc ")[1].split())
    assert code == 0, printed
    assert "1 of 2 claims left to look up" in printed
    assert findings.load(FOUND) == findings.load("findings/whole.json")


def test_a_command_to_copy_is_whole_on_its_line_however_long_the_name(chamber):
    long = f"findings/{'a-long-name-' * 8}.json"
    chamber(listed(FALSE_CITATION), settles_nothing())
    stopped = cbc("clerk", RECORD, "--out", long, "--max-cost", "0")[1]
    finished = cbc("clerk", "--resume", long)[1]
    refused = cbc("clerk", "--resume", long)[1]
    for printed, line in (
        (stopped, f"Carry on with a higher limit: cbc clerk --resume {long} --max-cost 1.01"),
        (finished, f"Print them again with: cbc findings {long}"),
        (refused, f"Print it with: cbc findings {long}"),
    ):
        assert line in printed.splitlines(), printed


def test_max_cost_0_lists_the_claims_and_looks_none_up(chamber):
    api = chamber(listed(FALSE_CITATION))
    code, printed = cbc("clerk", RECORD, "--max-cost", "0")
    assert code == 0
    assert len(api.requests) == 1
    assert "0 of 1 claims" in printed


@pytest.mark.parametrize(
    ("failure", "said_so"),
    [
        (dropped(), "The connection to Claude was lost"),
        (blocks(*opened(CITIES), cut=True), "The connection to Claude was lost"),
        (error_event(), "Claude replied with an error: Overloaded"),
        (
            status(400, "invalid_request_error", "Web search is not enabled for this organization"),
            "Web search is not enabled",
        ),
    ],
    ids=["lost", "lost after a page", "an error in the stream", "a refused request"],
)
def test_a_lookup_cut_off_keeps_what_was_found(chamber, failure, said_so):
    chamber(
        listed(FALSE_CITATION, TRUE_CLAIM),
        finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"),
        failure,
    )
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert said_so in flat(printed)
    assert "counted in no file, though it may have been charged" in flat(printed)
    assert f"Carry on with: cbc clerk --resume {FOUND}" in printed
    first, second = findings.load(FOUND)["claims"]
    assert first["finding"]["verdict"] == "contradicted"
    assert second["finding"] is None

    chamber(finds(EXPECTATIONS, "than Pip", "SUPPORTED"))
    assert cbc("clerk", "--resume", FOUND)[0] == 0
    assert findings.count(findings.load(FOUND)) == {
        "supported": 1, "contradicted": 1, "unsettled": 0,
    }  # fmt: skip


def test_what_was_paid_for_in_a_lookup_that_was_cut_off_is_counted(chamber):
    # The first reply came back whole, paused, with three searches in it. The next was lost.
    paused = blocks(*search("x", CITIES), stop_reason="pause_turn", usage=used(searches=3))
    chamber(listed(FALSE_CITATION), paused, dropped())
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert "The connection to Claude was lost" in printed
    kept = findings.load(FOUND)
    assert [entry["stop_reason"] for entry in kept["cut_off"]] == ["pause_turn"]
    assert kept["claims"][0]["finding"] is None
    spent = findings.cost(kept)
    assert spent > 3 * SEARCH_PRICE
    assert f"The replies that came back whole cost about {dollars(spent)}." in flat(printed)
    assert "is not kept" not in flat(printed)
    assert "3 web searches included" in cbc("findings", FOUND)[1]

    # It still counts against the limit, and in the total, once the file is carried on.
    code, printed = cbc("clerk", "--resume", FOUND, "--max-cost", "0.03")
    assert code == 0 and "Stopped before claim 1" in printed
    chamber(finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    assert cbc("clerk", "--resume", FOUND)[0] == 0
    assert findings.cost(findings.load(FOUND)) > spent + SEARCH_PRICE


def test_a_list_that_was_paid_for_and_lost_is_said_to_have_cost(chamber):
    chamber(BAD_LISTS["backwards"], dropped())
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    one = dollars(estimate_cost("claude-haiku-5-5", USAGE))
    assert "This run wrote no findings file." in flat(printed)
    assert f"The replies that came back whole cost about {one}." in flat(printed)


def test_a_key_refused_at_the_second_try_still_says_what_the_first_cost(chamber):
    chamber(BAD_LISTS["backwards"], status(401, "authentication_error", "key switched off"))
    code, printed = cbc("clerk", RECORD)
    assert code == 2
    one = dollars(estimate_cost("claude-haiku-5-5", USAGE))
    assert "Claude's own reason: key switched off" in printed
    said = f"This run wrote no findings file. The replies that came back whole cost about {one}."
    assert said in flat(printed)


def test_a_model_with_no_listed_price_is_refused_before_it_is_asked(chamber):
    api = chamber(listed(FALSE_CITATION))
    code, printed = cbc("clerk", RECORD, "--model", "claude-haiku-4-5")
    assert code == 2
    assert "There is no listed price for the model 'claude-haiku-4-5'" in flat(printed)
    assert api.requests == []


@pytest.mark.parametrize(
    ("out", "why"),
    [
        ("a-file/x.json", "The findings cannot be written to"),
        ("sittings", "--out names a file, not a folder"),
        ("new/", "--out names a file, not a folder"),
        (f"findings/{'x' * 300}.json", "name is too long for this folder"),
    ],
)
def test_a_place_that_cannot_hold_the_file_is_refused_before_anything_is_paid(chamber, out, why):
    api = chamber(listed(FALSE_CITATION))
    Path("a-file").write_text("Not a folder.", encoding="utf-8")
    code, printed = cbc("clerk", RECORD, "--out", out)
    assert (code, why in flat(printed)) == (2, True), printed
    assert api.requests == []


def test_a_page_that_could_not_be_kept_does_not_cost_the_finding(chamber):
    Path("findings").mkdir()
    Path("findings/pages").write_text("In the way.", encoding="utf-8")
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    code, printed = cbc("clerk", RECORD)
    assert code == 0
    assert "No copy of its pages could be kept in findings/pages" in flat(printed)
    assert findings.load(FOUND)["claims"][0]["finding"]["verdict"] == "contradicted"
    code, printed = cbc("findings", FOUND)
    assert code == 0
    assert "Pages cited: 1. Kept here, and checked again: 0." in flat(printed)


def test_two_runs_on_one_file_never_write_over_each_other(chamber, monkeypatch):
    script = [
        listed(FALSE_CITATION, TRUE_CLAIM),
        finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"),
        finds(EXPECTATIONS, "than Pip", "SUPPORTED"),
    ]
    chamber(*script, script[2])
    assert cbc("clerk", RECORD, "--max-cost", "0.01")[0] == 0
    assert findings.unfinished(findings.load(FOUND)) == 1
    look_up = clerk.look_up

    def another_run_first(*args):
        # While this run waits for its reply, another carries the same file to its end.
        monkeypatch.setattr(clerk, "look_up", look_up)
        assert cbc("clerk", "--resume", FOUND)[0] == 0
        saved.append(Path(FOUND).read_bytes())
        return look_up(*args)

    saved = []
    monkeypatch.setattr(clerk, "look_up", another_run_first)
    code, printed = cbc("clerk", "--resume", FOUND)
    assert code == 1
    assert f"Another run has changed {FOUND}" in flat(printed)
    one = dollars(estimate_cost("claude-haiku-5-5", USAGE) + SEARCH_PRICE)
    assert f"What this run asked last cost about {one} and is not kept there." in flat(printed)
    assert [Path(FOUND).read_bytes()] == saved
    assert findings.unfinished(findings.load(FOUND)) == 0


@pytest.mark.parametrize("saves", [1, 2], ids=["the list", "a finding"])
def test_a_file_changed_just_after_this_run_saved_it_is_left_alone(chamber, monkeypatch, saves):
    api = chamber(listed(FALSE_CITATION, TRUE_CLAIM), then=settles_nothing())
    save_it, done = findings.save, []

    def and_another_run_saves(sheet, path, **how):
        save_it(sheet, path, **how)
        done.append(path)
        if len(done) == saves:
            save_it(findings.load(path) | {"made_with": "another run"}, path)

    monkeypatch.setattr(findings, "save", and_another_run_saves)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert f"Another run has changed {FOUND}" in flat(printed)
    assert "is not kept there" not in flat(printed)  # nothing had been asked since that save
    assert len(api.requests) == saves
    assert findings.load(FOUND)["made_with"] == "another run"


@pytest.mark.parametrize(
    ("stop", "code", "why"),
    [
        (dropped(), 1, "The connection to Claude was lost"),
        (status(401, "authentication_error", "key switched off"), 2, "key switched off"),
    ],
    ids=["a lost connection", "a refused key"],
)
@pytest.mark.parametrize("trouble", ["another run", "a full disk"])
def test_a_lookup_cut_off_says_why_and_that_what_it_paid_for_is_not_kept(
    chamber, monkeypatch, stop, code, why, trouble
):
    paused = blocks(*search("it", CITIES), stop_reason="pause_turn", usage=used(pages=0))
    api = chamber(listed(FALSE_CITATION), paused, then=stop)
    ask, save_it = clerk._ask, findings.save

    def full(*args, **how):
        raise OSError(28, "No space left on device")

    def and_then_trouble(*args):
        if len(api.requests) == 2:  # the lookup is paused, and paid for
            if trouble == "another run":
                save_it(findings.load(FOUND) | {"made_with": "another run"}, FOUND)
            else:
                monkeypatch.setattr(findings, "save", full)
        return ask(*args)

    monkeypatch.setattr(clerk, "_ask", and_then_trouble)
    stopped, printed = cbc("clerk", RECORD)
    assert stopped == code
    assert why in flat(printed)
    spent = dollars(2 * estimate_cost("claude-haiku-5-5", USAGE) + SEARCH_PRICE)
    assert (
        f"The replies that came back whole cost about {spent}. What was asked last was paid for "
        "and is not kept."
    ) in flat(printed)
    if trouble == "another run":
        assert f"Another run has changed {FOUND}, so it was left as it is." in flat(printed)
        assert "are kept in" not in flat(printed)  # nobody here knows what the file holds now
    else:
        assert f"The findings so far (0 of 1 claims) are kept in {FOUND}." in flat(printed)
    assert f"Carry on with: cbc clerk --resume {FOUND}" in printed.splitlines()
    # The file is as it was, or as the other run left it.
    sheet = findings.load(FOUND)
    assert sheet["cut_off"] == []
    assert (sheet["made_with"] == "another run") is (trouble == "another run")


def test_another_runs_change_is_told_even_when_this_run_had_paid_for_nothing(chamber, monkeypatch):
    api = chamber(listed(FALSE_CITATION), then=dropped())
    ask = clerk._ask

    def and_another_run_saves(*args):
        if len(api.requests) == 1:  # the lookup's first request, which is about to be lost
            findings.save(findings.load(FOUND) | {"made_with": "another run"}, FOUND)
        return ask(*args)

    monkeypatch.setattr(clerk, "_ask", and_another_run_saves)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert "The connection to Claude was lost" in printed
    assert f"Another run has changed {FOUND}, so it was left as it is." in flat(printed)
    assert "is not kept" not in flat(printed)
    assert findings.load(FOUND)["made_with"] == "another run"


def test_a_file_that_cannot_be_read_before_a_lookup_is_not_said_to_have_cost(chamber, monkeypatch):
    api = chamber(listed(FALSE_CITATION))
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0

    def refused(*args):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(desk, "_same", refused)
    code, printed = cbc("clerk", "--resume", FOUND)
    assert code == 1
    assert f"The findings could not be read or saved at {FOUND}: Permission denied." in flat(
        printed
    )
    assert "is not kept" not in flat(printed)
    assert len(api.requests) == 1


def test_a_list_that_could_not_be_saved_is_said_to_have_cost(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION))

    def full(*args, **how):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(findings, "save", full)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    one = dollars(estimate_cost("claude-haiku-5-5", USAGE))
    said = f"This run wrote no findings file. The replies that came back whole cost about {one}."
    assert said in flat(printed)
    assert "could not be used" not in printed  # the list was good; the disk was full


def test_a_file_changed_just_after_it_was_read_stops_the_run_before_it_pays(chamber, monkeypatch):
    lookup = finds(CITIES, BEST_OF_TIMES, "CONTRADICTED")
    api = chamber(listed(FALSE_CITATION, TRUE_CLAIM), then=lookup)
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    what_it_costs = desk._what_it_costs

    def another_run_first(*args):
        # This run has read the file and has not begun. Another files the first claim meanwhile.
        monkeypatch.setattr(desk, "_what_it_costs", what_it_costs)
        assert cbc("clerk", "--resume", FOUND, "--max-cost", "0.001")[0] == 0
        saved.append(Path(FOUND).read_bytes())
        return what_it_costs(*args)

    saved = []
    monkeypatch.setattr(desk, "_what_it_costs", another_run_first)
    code, printed = cbc("clerk", "--resume", FOUND)
    assert code == 1
    assert f"Another run has changed {FOUND}" in flat(printed)
    assert len(api.requests) == 2
    assert [Path(FOUND).read_bytes()] == saved


def test_a_file_that_went_away_during_a_lookup_is_not_said_to_hold_anything(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    look_up = clerk.look_up

    def and_the_file_goes(*args):
        found = look_up(*args)
        Path(FOUND).rename("findings/elsewhere.json")
        return found

    monkeypatch.setattr(clerk, "look_up", and_the_file_goes)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert f"There is no file at {FOUND} any more." in flat(printed)
    assert "are kept in" not in flat(printed)
    # Both replies and the search were paid for, and the screen says so.
    spent = 2 * estimate_cost("claude-haiku-5-5", USAGE) + SEARCH_PRICE
    assert f"The replies that came back whole cost about {dollars(spent)}." in flat(printed)


def test_a_file_that_went_away_before_a_lookup_stops_the_run_before_it_pays(chamber, monkeypatch):
    api = chamber(listed(FALSE_CITATION))
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    what_it_costs = desk._what_it_costs

    def and_the_file_goes(*args):
        Path(FOUND).unlink()
        return what_it_costs(*args)

    monkeypatch.setattr(desk, "_what_it_costs", and_the_file_goes)
    code, printed = cbc("clerk", "--resume", FOUND)
    assert code == 1
    assert f"There is no file at {FOUND} any more." in flat(printed)
    assert "is not kept" not in flat(printed) and "could not be read" not in flat(printed)
    assert len(api.requests) == 1


def test_a_folder_that_can_no_longer_be_read_hides_neither_the_cost_nor_the_command(
    chamber, monkeypatch
):
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    look_up, stat, read_bytes = clerk.look_up, Path.stat, Path.read_bytes

    def shut(real):
        def refused(path, *args, **how):
            if path.name == Path(FOUND).name:
                raise PermissionError(13, "Permission denied")
            return real(path, *args, **how)

        return refused

    def and_the_folder_is_shut(*args):
        found = look_up(*args)
        monkeypatch.setattr(Path, "stat", shut(stat))
        monkeypatch.setattr(Path, "read_bytes", shut(read_bytes))
        return found

    monkeypatch.setattr(clerk, "look_up", and_the_folder_is_shut)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert "could not be read or saved" in flat(printed)
    assert "Permission denied" in flat(printed)
    assert "What was asked last was paid for and is not kept." in flat(printed)
    spent = 2 * estimate_cost("claude-haiku-5-5", USAGE) + SEARCH_PRICE
    assert f"The replies that came back whole cost about {dollars(spent)}." in flat(printed)
    assert f"Carry on with: cbc clerk --resume {FOUND}" in printed.splitlines()


def test_a_findings_file_can_be_read_from_a_pipe(filed):
    out, into = os.pipe()
    os.write(into, Path(FOUND).read_bytes())
    os.close(into)
    code, printed = cbc("findings", f"/dev/fd/{out}")
    os.close(out)
    assert code == 0, printed
    assert "The file holds." in printed


def test_a_file_that_lists_no_request_does_not_hold(filed):
    filed["listing"] = []
    findings.save(filed, FOUND)
    code, printed = cbc("findings", FOUND)
    assert code == 1
    assert "it holds no request for the list of claims" in flat(printed)


def test_the_screen_says_that_the_limit_does_not_hold_the_list_back(chamber):
    chamber(listed(FALSE_CITATION))
    printed = cbc("clerk", RECORD, "--max-cost", "0")[1]
    said = "The list of claims comes first, and the limit does not hold it back."
    assert said in flat(printed.split("The clerk is reading")[0])


# How a reply that arrives to its end can be no reply at all, and the error the SDK then raises.
SPOILED = {
    "a search that never began": (lambda sent: b"server_tool_use" not in sent, "IndexError"),
    "a reply that never began": (lambda sent: b"message_start" not in sent, "AssertionError"),
    "nothing but its end": (lambda sent: b"message_stop" in sent, "AssertionError"),
    "words that are not JSON": (lambda sent: True, "ValueError"),
}


@pytest.mark.parametrize(("keeps", "error"), SPOILED.values(), ids=SPOILED)
def test_a_reply_that_cannot_be_read_stops_the_run_and_keeps_the_rest(
    chamber, monkeypatch, keeps, error
):
    asked, _ = search("anything", CITIES)
    words = '{"query": }' if error == "ValueError" else asked["input"]
    broken = blocks(asked | {"input": words}, usage=used())
    events_for = fake_api.events_for

    def spoiled(plan, *args):
        events, cut = events_for(plan, *args)
        return [sent for sent in events if plan is not broken or keeps(sent)], cut

    monkeypatch.setattr(fake_api, "events_for", spoiled)
    chamber(listed(FALSE_CITATION), broken, settles_nothing())
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert f"A reply from Claude could not be read ({error})." in printed
    assert "(0 of 1 claims)" in printed
    assert cbc("clerk", "--resume", FOUND)[0] == 0


def test_a_file_changed_between_two_lookups_stops_the_run_before_it_pays(chamber, monkeypatch):
    api = chamber(listed(FALSE_CITATION, TRUE_CLAIM), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    keep_pages = findings.keep_pages

    def meddle(*args):
        keep_pages(*args)
        findings.save(findings.load(FOUND) | {"made_with": "another run"}, FOUND)

    monkeypatch.setattr(findings, "keep_pages", meddle)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert f"Another run has changed {FOUND}" in flat(printed)
    assert len(api.requests) == 2
    assert findings.load(FOUND)["made_with"] == "another run"


def test_a_record_that_had_to_be_named_is_named_in_every_command(chamber):
    chamber(listed(FALSE_CITATION, TRUE_CLAIM), then=settles_nothing())
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    Path(RECORD).rename("sittings/moved to.json")
    named = "--record 'sittings/moved to.json'"
    where = ("--record", "sittings/moved to.json")
    stopped = cbc("clerk", "--resume", FOUND, *where, "--max-cost", "0")[1]
    unfinished = cbc("findings", FOUND, *where)[1]
    finished = cbc("clerk", "--resume", FOUND, *where)[1]
    refused = cbc("clerk", "--resume", FOUND, *where)[1]
    for printed, line in (
        (stopped, f"Carry on with a higher limit: cbc clerk --resume {FOUND} {named} --max-cost"),
        (unfinished, f"Carry on with: cbc clerk --resume {FOUND} {named}"),
        (finished, f"Print them again with: cbc findings {FOUND} {named}"),
        (refused, f"Print it with: cbc findings {FOUND} {named}"),
    ):
        assert any(found.startswith(line) for found in printed.splitlines()), printed


@pytest.mark.parametrize(
    "stop",
    [dropped(), status(401, "authentication_error", "key switched off"), blocks(cut=True)],
    ids=["a lost connection", "a refused key", "a reply cut short"],
)
def test_a_run_cut_off_names_a_record_that_had_to_be_named(chamber, stop):
    chamber(listed(FALSE_CITATION), stop, stop, stop)
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    Path(RECORD).rename("sittings/moved to.json")
    where = ("--record", "sittings/moved to.json")
    printed = cbc("clerk", "--resume", FOUND, *where)[1]
    line = f"Carry on with: cbc clerk --resume {FOUND} --record 'sittings/moved to.json'"
    assert line in printed.splitlines()


def test_a_save_that_failed_names_a_record_that_had_to_be_named(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION), then=settles_nothing())
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    Path(RECORD).rename("moved.json")

    def full(*args, **how):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(findings, "save", full)
    printed = cbc("clerk", "--resume", FOUND, "--record", "moved.json")[1]
    assert "No space left on device" in flat(printed)
    line = f"Carry on with: cbc clerk --resume {FOUND} --record moved.json"
    assert line in printed.splitlines()


def test_a_record_outside_this_folder_is_named_in_a_command_that_works(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION, TRUE_CLAIM), then=settles_nothing())
    Path("elsewhere").mkdir()
    monkeypatch.chdir("elsewhere")
    stopped = cbc("clerk", f"../{RECORD}", "--max-cost", "0")[1]
    [line] = [line for line in stopped.splitlines() if line.startswith("Carry on")]
    command = shlex.split(line.split(": cbc ")[1])
    assert command[-4:-2] == ["--record", f"../{RECORD}"]
    code, finished = cbc(*command)
    assert code == 0, finished
    [line] = [line for line in finished.splitlines() if line.startswith("Print them again")]
    code, printed = cbc(*shlex.split(line.split(": cbc ")[1]))
    assert code == 0, printed


def test_a_reply_with_no_end_is_never_taken_for_a_whole_one(personas):
    # A connection can also close with no error at all. The end of the message is what counts.
    class Stream:
        def __enter__(self):
            return iter([SimpleNamespace(type="message_start")])

        def __exit__(self, *raised):
            return False

    client = SimpleNamespace(messages=SimpleNamespace(stream=lambda **request: Stream()))
    settings = {"model": clerk.DEFAULT_CLERK, "effort": "high"}
    with pytest.raises(ReplyLost, match="stopped before it was whole"):
        clerk.list_claims(client, a_sitting(personas), settings, [])


def test_live_findings_and_a_stand_ins_do_not_go_in_one_file(chamber):
    chamber(listed(FALSE_CITATION))
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    out = io.StringIO()
    # A client handed in is a stand-in's: only the real command builds its own.
    assert main(["clerk", "--resume", FOUND], client=object(), out=out) == 2
    assert "do not go in one file" in flat(out.getvalue())


def test_a_stop_by_hand_keeps_what_was_found(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION))

    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(clerk, "look_up", stop)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert "Stopped." in printed
    assert "(0 of 1 claims)" in printed


def test_a_finding_that_could_not_be_saved_is_not_said_to_be_kept(chamber, monkeypatch):
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    real = findings.save

    def full(sheet, path, **how):
        if how:
            return real(sheet, path, **how)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(findings, "save", full)
    code, printed = cbc("clerk", RECORD)
    assert code == 1
    assert "could not be read or saved" in flat(printed)
    assert "No space left on device" in flat(printed)
    assert "(0 of 1 claims)" in printed
    # It was paid for all the same: two replies, and one search.
    spent = 2 * estimate_cost("claude-haiku-5-5", USAGE) + SEARCH_PRICE
    assert f"The replies that came back whole cost about {dollars(spent)}." in flat(printed)


def test_no_key_and_a_refused_key_are_said_plainly(chamber, monkeypatch):
    chamber(then=status(401, "authentication_error", "invalid x-api-key"))
    code, printed = cbc("clerk", RECORD)
    assert code == 2
    assert "Claude did not accept the API key.\nClaude's own reason: invalid x-api-key" in printed
    assert printed.endswith("\nThis run wrote no findings file.\n")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    code, printed = cbc("clerk", RECORD)
    assert code == 2
    assert "The CBC needs a Claude API key to look claims up." in printed
    assert list(Path("findings").iterdir()) == []


def test_a_key_refused_part_of_the_way_says_what_is_kept(chamber):
    long = "This key was switched off by an administrator of the workspace it belongs to, " * 2
    chamber(listed(FALSE_CITATION), then=status(401, "authentication_error", long))
    code, printed = cbc("clerk", RECORD)
    assert code == 2
    assert f"Claude's own reason: {flat(long)}" in flat(printed)
    assert f"(0 of 1 claims) are kept in {FOUND}." in flat(printed)
    assert f"Carry on with: cbc clerk --resume {FOUND}" in printed
    assert max(len(line) for line in printed.splitlines()) <= 78


# --- What it refuses before it asks ---------------------------------------------------------------


def test_what_the_clerk_will_not_begin(chamber, personas):
    api = chamber(listed(FALSE_CITATION), settles_nothing())
    record = a_sitting(personas)
    save(record | {"speeches": record["speeches"][:4]}, "sittings/part.json")
    broken = copy.deepcopy(record)
    broken["speeches"][1]["sentences"][1] = "Dickens wrote it."
    save(broken, "sittings/broken.json")
    for args, why in (
        ([], "Name the record of a finished sitting"),
        (["sittings/none.json"], "Could not read a record"),
        (["sittings/part.json"], "is not finished"),
        (["sittings/broken.json"], "does not hold"),
        ([RECORD, "--record", RECORD], "--record goes with --resume"),
        (["--resume", "findings/none.json"], "Could not read findings"),
        (["--resume", RECORD], "Could not read findings"),
        (["--resume", FOUND, "--model", "claude-opus-5-6"], "--resume carries on"),
        ([RECORD, "--max-cost", "-1"], "--max-cost must be"),
    ):
        code, printed = cbc("clerk", *args)
        assert (code, why in flat(printed)) == (2, True), (args, printed)
    assert api.requests == []

    assert cbc("clerk", RECORD)[0] == 0
    before = Path(FOUND).read_bytes()
    code, printed = cbc("clerk", RECORD)
    assert code == 2 and "already exists" in flat(printed)
    code, printed = cbc("clerk", "--resume", FOUND)
    assert code == 2 and "has been looked up" in flat(printed)
    assert Path(FOUND).read_bytes() == before
    assert len(api.requests) == 2


def test_a_sitting_with_a_silent_speaker_can_still_be_looked_up(chamber, personas):
    record = a_sitting(personas)
    for speech in record["speeches"]:
        if speech["seat"] == "Omnibus":
            speech.update(state="declined", stop_reason="refusal", segments=[], sentences=[])
    save(record, "sittings/quiet.json")
    api = chamber(listed(FALSE_CITATION), settles_nothing())
    code, printed = cbc("clerk", "sittings/quiet.json")
    assert code == 0, printed
    sent = api.requests[0]["body"]["messages"][0]["content"]
    assert sent.count("(No speech was given.)") == 3


def test_a_file_begun_under_other_instructions_is_not_carried_on(chamber, monkeypatch):
    api = chamber(listed(FALSE_CITATION))
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    monkeypatch.setattr(clerk, "LOOKING_UP", clerk.LOOKING_UP + " Be brief.")
    code, printed = cbc("clerk", "--resume", FOUND)
    assert code == 2 and "instructions have changed" in flat(printed)
    assert len(api.requests) == 1


# --- The check of a findings file ---------------------------------------------------------------


@pytest.fixture
def filed(chamber):
    """A finished findings file: a contradicted claim and a supported one."""
    chamber(
        listed(FALSE_CITATION, TRUE_CLAIM),
        finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"),
        finds(EXPECTATIONS, "than Pip", "SUPPORTED"),
    )
    assert cbc("clerk", RECORD)[0] == 0
    return findings.load(FOUND)


def set_at(sheet, *path, to):
    for step in path[:-1]:
        sheet = sheet[step]
    sheet[path[-1]] = to


FINDING = ("claims", 0, "finding")
WITNESS = (*FINDING, "witnesses", 0)
CHANGES = {
    "the verdict": ((*FINDING, "verdict"), "supported", "it is filed as supported"),
    "what the clerk said": ((*FINDING, "said"), "supported", "it is filed as contradicted"),
    "no witnesses": ((*FINDING, "witnesses"), [], "it is filed as contradicted"),
    "the reason": ((*FINDING, "why"), "Because.", "it is filed as contradicted"),
    "the passage": ((*WITNESS, "words"), BEST_OF_TIMES.replace("best", "last"), "do not stand"),
    "its place": ((*WITNESS, "start"), 0, "not as long as its words"),
    "its page": ((*WITNESS, "page"), 4, "a page the clerk did not open"),
    "its check": ((*WITNESS, "check"), "unresolved", "it names a page, yet"),
    "a page with no text": ((*FINDING, "pages", 0, "characters"), None, "did not come back as"),
    "a page's fingerprint": ((*FINDING, "pages", 0, "sha256"), None, "no fingerprint"),
    "a fingerprint that is a path": ((*FINDING, "pages", 0, "sha256"), "../x", "no fingerprint"),
    "a title that is no text": ((*FINDING, "pages", 0, "title"), None, "where words belong"),
    "a report that is a number": ((*FINDING, "report"), 3, "where words belong"),
    "a verdict of its own": ((*FINDING, "said"), "proven", "what the clerk said is no verdict"),
    "the start": (("started",), 3, "where words belong"),
    "the model": (("clerk", "model"), "claude-none", "no listed price"),
    "the requests cut off": (("cut_off",), [{}], "not shaped like"),
    "half a letter": (("claims", 0, "claim"), "\ud83d", "cannot be written as UTF-8"),
    "a place off the page": ((*FINDING, "pages", 0, "characters"), 3, "not on the page"),
    "the speaker's words": (("claims", 0, "words"), "I never said it.", "its words is not"),
    "the speaker": (("claims", 0, "seat"), "Broad", "its seat is not the record's"),
    "the sentence": (("claims", 0, "first"), 0, "its words is not"),
    "a speech that is not there": (("claims", 0, "speech"), 12, "points at no sentences"),
    "the claim's number": (("claims", 0, "n"), 3, "it is numbered 3"),
    "an empty claim": (("claims", 0, "claim"), " ", "it says nothing"),
    "the format": (("format",), "cbc-findings/9", "the format is"),
    "the record": (("record", "sha256"), "0" * 64, "made from another record"),
    "the motion": (("record", "motion"), "Another.", "the motion is not the record's"),
    "the provenance": (("provenance",), "true", "the provenance is"),
    "the claims": (("claims",), [3], "not shaped like"),
    "the listing": (("listing",), [{}], "not shaped like"),
    "the effort": (("clerk", "effort"), "a lot", "effort must be one of"),
}


@pytest.mark.parametrize(("where", "to", "why"), CHANGES.values(), ids=CHANGES)
def test_a_changed_file_does_not_hold(filed, where, to, why):
    set_at(filed, *where, to=to)
    Path(FOUND).write_text(json.dumps(filed), encoding="utf-8")
    code, printed = cbc("findings", FOUND)
    assert code == 1
    assert "do not hold" in flat(printed)
    assert why in flat(printed)


@pytest.mark.parametrize("junk", ["[]", "3", '"x"', "{}", "nonsense", '{"record": {}}'])
def test_a_file_of_another_kind_gets_a_plain_verdict(chamber, junk):
    Path("findings").mkdir()
    Path(FOUND).write_text(junk, encoding="utf-8")
    code, printed = cbc("findings", FOUND)
    assert code == 1
    assert "Could not read findings" in flat(printed)


def test_a_kept_page_that_was_changed_is_told_from_the_one_that_was_read(filed):
    name = filed["claims"][0]["finding"]["pages"][0]["sha256"]
    page = Path("findings/pages") / f"{name}.txt"
    assert page.read_text(encoding="utf-8") == CITIES["text"]
    page.write_text(CITIES["text"] + " ", encoding="utf-8")
    code, printed = cbc("findings", FOUND)
    assert code == 1
    assert "is not the page the clerk read" in flat(printed)
    # With the copy gone, the rest of the file is still checked, and the screen says so.
    page.unlink()
    code, printed = cbc("findings", FOUND)
    assert code == 0
    assert "Pages cited: 2. Kept here, and checked again: 1." in flat(printed)


def test_a_findings_file_finds_its_record_or_says_how_to_name_it(filed):
    Path(RECORD).rename("sittings/moved.json")
    code, printed = cbc("findings", FOUND)
    assert code == 1
    assert "Name the sitting's record with --record." in flat(printed)
    assert cbc("findings", FOUND, "--record", "sittings/moved.json")[0] == 0


# --- Words from outside, on a terminal ------------------------------------------------------------


def test_nothing_a_page_says_can_reach_the_terminal_as_a_command(chamber):
    escape = "\x1b[2J\x1b]0;owned\x07"
    page = {
        "url": f"https://books.example/{'a-long-path/' * 12}{escape}",
        "title": f"A page{escape}\u202e backwards",
        "text": f"Before. The words {escape} themselves. After.",
    }
    words = f"The words {escape} themselves."
    chamber(listed(FALSE_CITATION), finds(page, words, "CONTRADICTED", f"See{escape}."))
    _, printed = cbc("clerk", RECORD)
    printed += cbc("findings", FOUND, "--reports")[1]
    assert not any(letter in printed for letter in "\x1b\x07\u202e")
    # What is kept is what the page held, letter for letter.
    kept = findings.load(FOUND)["claims"][0]["finding"]
    assert kept["witnesses"][0]["words"] == words
    wide = [line for line in printed.splitlines() if len(line) > WIDTH]
    assert wide and all(line.strip().startswith("https://books.example/") for line in wide)


@pytest.mark.parametrize(
    "where",
    [
        ("format",), ("provenance",), ("started",), ("record", "file"), ("record", "motion"),
        ("clerk", "model"), ("clerk", "effort"), (*FINDING, "verdict"), (*FINDING, "said"),
        (*FINDING, "why"), (*WITNESS, "check"), ("claims", 0, "n"), ("claims", 0, "seat"),
        ("claims", 0, "claim"), (*FINDING, "pages", 0, "sha256"),
    ],
    ids=lambda where: ".".join(map(str, where)),
)  # fmt: skip
def test_nothing_in_a_changed_file_can_reach_the_terminal_as_a_command(filed, where):
    set_at(filed, *where, to="\x1b[2J\x07")
    findings.save(filed, FOUND)
    for args in (("findings", FOUND, "--reports"), ("clerk", "--resume", FOUND), ("exam", FOUND)):
        printed = cbc(*args)[1]
        assert printed and "\x1b" not in printed and "\x07" not in printed


def test_a_claim_in_a_changed_file_is_made_safe_before_it_is_looked_up(chamber):
    chamber(listed(FALSE_CITATION), settles_nothing())
    assert cbc("clerk", RECORD, "--max-cost", "0")[0] == 0
    sheet = findings.load(FOUND)
    sheet["claims"][0]["claim"] = "Great\x1b[2J\x07 Expectations opens so."
    findings.save(sheet, FOUND)
    code, printed = cbc("clerk", "--resume", FOUND)
    assert code == 0, printed
    assert "[1 of 1] Great" in printed
    assert "\x1b" not in printed and "\x07" not in printed


def test_a_count_of_searches_that_is_missing_is_counted_as_none(filed):
    filed["claims"][0]["finding"]["asked"][0]["usage"]["web_searches"] = None
    findings.save(filed, FOUND)
    code, printed = cbc("findings", FOUND)
    assert code == 0, printed
    assert "1 web search included" in flat(printed)


def test_text_that_utf_8_cannot_hold_never_stops_a_save(personas):
    half = "\ud83d"
    assert clerk.plain_utf8(f"a{half}b") == "a?b"
    text = json.dumps(
        {"claims": [{"speech": 1, "first_sentence": 1, "last_sentence": 1, "claim": half}]}
    )
    assert clerk.read_list(text, a_sitting(personas))[0]["claim"] == "?"


# --- The real sittings --------------------------------------------------------------------------


def test_a_real_sitting_can_be_put_to_the_clerk():
    # Nothing is sent: this checks only that the first request can be built from a record that
    # was really made, and that every sentence of it is there to point at.
    root = Path(__file__).resolve().parent.parent
    record = load(root / "sittings" / "first-sitting-fable-5-2.json")
    settings = {"model": clerk.DEFAULT_CLERK, "effort": clerk.DEFAULT_CLERK_EFFORT}
    [message] = clerk.listing_request(record, settings)["messages"]
    for speech in record["speeches"]:
        for sentence in speech["sentences"]:
            assert sentence in message["content"]
