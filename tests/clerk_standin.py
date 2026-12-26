"""A scripted clerk and a tiny web, in the shapes the API gives them.

The pages, the claims and the replies here are written for the tests. A citation is built from
the page itself, as the API builds one, so a test that wants a false one has to forge it.
"""

import json

from fake_api import blocks
from judge_standin import USAGE

CITIES = {
    "url": "https://books.example/a-tale-of-two-cities",
    "title": "A Tale of Two Cities, Book the First",
    "text": (
        "A TALE OF TWO CITIES. By Charles Dickens. Chapter I, The Period. It was the best of "
        "times, it was the worst of times, it was the age of wisdom."
    ),
}
EXPECTATIONS = {
    "url": "https://books.example/great-expectations",
    "title": "Great Expectations, Chapter I",
    "text": (
        "GREAT EXPECTATIONS. By Charles Dickens. Chapter I. My father's family name being "
        "Pirrip, and my Christian name Philip, my infant tongue could make of both names "
        "nothing longer or more explicit than Pip."
    ),
}


def used(searches=1, pages=1, **tokens):
    counts = {"web_search_requests": searches, "web_fetch_requests": pages}
    return USAGE | tokens | {"server_tool_use": counts}


def said(text, *citations):
    return {"type": "text", "text": text, "citations": list(citations)}


def search(query, *pages, number=1, error=None):
    """A web search and its results. The API sends what a result says in a sealed form."""
    use = f"srvtoolu_search_{number}"
    results = [
        {
            "type": "web_search_result",
            "url": page["url"],
            "title": page["title"],
            "encrypted_content": "sealed",
            "page_age": None,
        }
        for page in pages
    ]
    if error:
        results = {"type": "web_search_tool_result_error", "error_code": error}
    return [
        {"type": "server_tool_use", "id": use, "name": "web_search", "input": {"query": query}},
        {"type": "web_search_tool_result", "tool_use_id": use, "content": results},
    ]


def opened(page, number=1, *, error=None):
    """A page the clerk opened, whole, or the error that came in its place."""
    use = f"srvtoolu_fetch_{number}"
    if error:
        content = {"type": "web_fetch_tool_result_error", "error_code": error}
    else:
        source = page.get("source") or {
            "type": "text",
            "media_type": "text/plain",
            "data": page["text"],
        }
        content = {
            "type": "web_fetch_result",
            "url": page["url"],
            "retrieved_at": "2026-12-25T12:00:00Z",
            "content": {
                "type": "document",
                "title": page["title"],
                "source": source,
                "citations": {"enabled": True},
            },
        }
    return [
        {"type": "server_tool_use", "id": use, "name": "web_fetch", "input": {"url": page["url"]}},
        {"type": "web_fetch_tool_result", "tool_use_id": use, "content": content},
    ]


def cites(page, words, index=0, *, start=None):
    """A citation of `words` on a page. With `start` given, it states that place, true or not."""
    place = page["text"].index(words) if start is None else start
    return {
        "type": "char_location",
        "cited_text": words,
        "document_index": index,
        "document_title": page["title"],
        "start_char_index": place,
        "end_char_index": place + len(words),
    }


def cites_a_snippet(page, words):
    """A citation of a search result's own summary, not of an opened page."""
    return {
        "type": "web_search_result_location",
        "cited_text": words,
        "url": page["url"],
        "title": page["title"],
        "encrypted_index": "sealed",
    }


def listed(*claims):
    """The reply to the first request. Each claim is (speech, first, last, words)."""
    names = ("speech", "first_sentence", "last_sentence", "claim")
    text = json.dumps({"claims": [dict(zip(names, claim, strict=True)) for claim in claims]})
    return blocks(said(text))


def finds(page, words, verdict, report="The page speaks to it."):
    """A lookup that opens one page, cites its words, and rules."""
    return blocks(
        said("I will look for the book."),
        *search("the book", page),
        *opened(page),
        said(report, cites(page, words)),
        said(f"\n\nVERDICT: {verdict}"),
        usage=used(),
    )


def settles_nothing():
    return blocks(
        *search("anything", number=1),
        said("I found no page on this.\n\nVERDICT: UNSETTLED"),
        usage=used(pages=0),
    )
