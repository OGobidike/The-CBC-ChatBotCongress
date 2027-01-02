"""A picture of who points at whose words.

A sitting is drawn as one line, and every speech on it is as wide as its words. Each pin that
checks is an arc from the passage that made it back to the sentence it names. A pin that does not
check has no arc, because nobody can say where it leads. The picture is made from the record
alone, and the same record always makes the same picture.
"""

import re
from collections.abc import Iterable, Sequence
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from cbc import chair
from cbc.printer import counted
from cbc.record import MOTION, RULING, count_checks, paper_sentences, ruling_on_the_table
from cbc.seats import SEATS

LIGHT = {
    "ground": "#ffffff",
    "ink": "#191919",
    "dim": "#666666",
    "lost": "#dc3c3d",
    "Broad": "#257de0",
    "Cicero": "#f47230",
    "Omnibus": "#00b894",
}
DARK = {
    "ground": "#0d1117",
    "ink": "#efefef",
    "dim": "#9c9c9c",
    "lost": "#eb6263",
    "Broad": "#338ced",
    "Cicero": "#e76624",
    "Omnibus": "#00a888",
}
STAND_IN = "STAND-IN RECORD: a script, not a debate"
FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"

# What XML has no way to write, and the other control characters.
_NOT_IN_A_FILE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")

WIDTH, MARGIN = 1200, 40
ONE = {"arcs": 170, "bar": 12, "line": 2, "dot": 4, "title": 24}  # a sitting by itself
MANY = {"arcs": 120, "bar": 7, "line": 1.5, "dot": 2.5, "title": 15}  # one of several


def draw(records: Sequence[dict[str, Any]], *, dark: bool = False) -> str:
    """The picture of one sitting, or of several side by side, as an SVG file's text."""
    colours = DARK if dark else LIGHT
    checks = dict.fromkeys(("exact", "relocated", "unresolved"), 0)
    for record in records:
        for name, count in count_checks(record).items():
            checks[name] += count
    parts = [f'<rect width="100%" height="100%" fill="{colours["ground"]}"/>']
    sittings = "" if len(records) == 1 else f" in {len(records)} sittings"
    heading = (
        f"{counted(sum(checks.values()), 'pin')}{sittings}: {checks['exact']} exact, "
        f"{checks['relocated']} relocated, {checks['unresolved']} unresolved"
    )
    if len(records) == 1:
        [record] = records
        title = _wrapped(record["motion"], 78)
        top = 50 + 30 * (len(title) - 1)
        parts += _title(title, MARGIN, 50, ONE["title"], colours, lead=30)
        parts.append(_text(heading, MARGIN, top + 32, 16, colours["ink"]))
        parts += _key(MARGIN, top + 62, colours, checks)
        base = top + 62 + 20 + ONE["arcs"]
        parts += _sitting(record, MARGIN, base, WIDTH - 2 * MARGIN, ONE, colours)
        height = base + 75
    else:
        parts.append(_text(heading, MARGIN, 50, 24, colours["ink"], weight=600))
        parts += _key(MARGIN, 84, colours, checks)
        wide, lead, top = (WIDTH - 3 * MARGIN) / 2, 19, 130
        for first in range(0, len(records), 2):
            titles = [
                _wrapped(f"{number}. {record['motion']}", 62)
                for number, record in enumerate(records[first : first + 2], start=first + 1)
            ]
            # There is room for two lines over the arcs. A longer motion moves its row down.
            base = top + 30 + lead * max(0, *(len(title) - 2 for title in titles)) + MANY["arcs"]
            for side, title in enumerate(titles):
                left = MARGIN + side * (wide + MARGIN)
                parts += _title(title, left, top, MANY["title"], colours, lead=lead)
                parts += _sitting(records[first + side], left, base, wide, MANY, colours)
            top = base + 65
        height = top - 10
    if any(record["provenance"] == "stand-in" for record in records):
        right = WIDTH - MARGIN
        parts.append(_text(STAND_IN, right, 24, 15, colours["lost"], "end", weight=600))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" role="img" '
        f"font-family={quoteattr(FONT)} aria-label={quoteattr(heading)}>\n"
        + "\n".join(parts)
        + "\n</svg>\n"
    )


def _sitting(
    record: dict[str, Any],
    left: float,
    base: float,
    wide: float,
    size: dict[str, float],
    colours: dict[str, str],
) -> list[str]:
    """One sitting: its sentences along the line, and the arcs above it."""
    spans, places = _laid_out(record, left, wide)
    alone = size is ONE
    blocks, labels = [], []
    for paper, sentences in places.items():
        seat = record["speeches"][paper - 1]["seat"] if paper in spans else None
        fill = colours[seat] if seat else colours["dim"]
        for number, (start, end) in enumerate(sentences):
            blocks.append(
                f'<rect data-paper="{paper}" data-sentence="{number}" x="{start:.1f}" '
                f'y="{base:.1f}" width="{max(end - start - 1.2, 0.8):.1f}" '
                f'height="{size["bar"]}" rx="1.5" fill="{fill}"/>'
            )
        if alone and not seat:
            name = "motion" if paper == MOTION else "ruling"
            labels.append(_text(name, sentences[0][0], base + 34, 13, colours["dim"]))
    for speech in record["speeches"]:
        start, end = spans[speech["n"]]
        declined = speech["state"] != "delivered"
        if declined:
            blocks.append(
                f'<rect class="declined" x="{start:.1f}" y="{base:.1f}" '
                f'width="{end - start:.1f}" height="{size["bar"]}" rx="1.5" fill="none" '
                f'stroke="{colours[speech["seat"]]}"/>'
            )
        if alone:
            middle = (start + end) / 2
            labels.append(_text(speech["seat"], middle, base + 34, 15, colours["ink"], "middle"))
            what = "declined" if declined else speech["round"]
            labels.append(_text(what, middle, base + 52, 13, colours["dim"], "middle"))
        elif declined:
            middle = (start + end) / 2
            labels.append(_text("declined", middle, base + 22, 11, colours["dim"], "middle"))
    held, due = len(record["speeches"]), len(chair.order())
    if held < due:
        note = f"stopped after {held} of {due} speeches"
        below = base + (68 if alone else 22)
        labels.append(_text(note, left + wide, below, 13, colours["dim"], "end"))
    return [*_arcs(record, spans, places, base, wide, size, colours), *blocks, *labels]


def _laid_out(
    record: dict[str, Any], left: float, wide: float
) -> tuple[dict[int, tuple[float, float]], dict[int | str, list[tuple[float, float]]]]:
    """Where each speech stands on the line, and where each sentence of each paper does."""
    gap, aside = wide * 0.012, wide * 0.018
    places: dict[int | str, list[tuple[float, float]]] = {}
    at = left
    for paper in (MOTION, RULING) if ruling_on_the_table(record) else (MOTION,):
        room = aside if paper == MOTION else 2 * aside
        places[paper] = _shared(paper_sentences(record, paper), at, at + room)
        at += room + gap
    # A declined speech has no words, and is drawn as if it had a few.
    words = [_words(_spoken(speech)) or 25 for speech in record["speeches"]]
    for_speeches = left + wide - at - gap * (len(words) - 1)
    spans = {}
    for speech, count in zip(record["speeches"], words, strict=True):
        end = at + for_speeches * count / sum(words)
        spans[speech["n"]] = (at, end)
        places[speech["n"]] = _shared(speech["sentences"], at, end)
        at = end + gap
    return spans, places


def _shared(sentences: Iterable[str], start: float, end: float) -> list[tuple[float, float]]:
    """A stretch of the line shared out among sentences, each by its words."""
    counts = [max(_words(one), 1) for one in sentences]
    a_word = (end - start) / max(sum(counts), 1)
    ends = [start + a_word * sum(counts[: number + 1]) for number in range(len(counts))]
    return list(zip([start, *ends], ends, strict=False))


def _arcs(
    record: dict[str, Any],
    spans: dict[int, tuple[float, float]],
    places: dict[int | str, list[tuple[float, float]]],
    base: float,
    wide: float,
    size: dict[str, float],
    colours: dict[str, str],
) -> list[str]:
    """Every pin of a sitting, in the order they were made."""
    made, lost, foot = [], [], base - 2
    for speech in record["speeches"]:
        start, end = spans[speech["n"]]
        said, whole = 0, max(_words(_spoken(speech)), 1)
        for part in speech["segments"]:
            said += _words(part["text"])
            at = start + (end - start) * said / whole
            for pin in part["pins"]:
                if pin["check"] == "unresolved":
                    up = size["arcs"] / 7
                    lost.append(
                        f'<path class="unresolved" d="M{at:.1f} {foot:.1f}v-{up:.1f}" '
                        f'stroke="{colours["lost"]}" stroke-width="{size["line"] + 1}"/>'
                    )
                    continue
                named = places[pin["paper"]][pin["first"] : pin["last"]]
                made.append((at, (named[0][0] + named[-1][1]) / 2, pin["check"], speech["seat"]))
    longest = max((at - to for at, to, _, _ in made), default=1)
    drawn = []
    for at, to, check, seat in made:
        across = (at - to) / 2
        # A half circle where there is room for one. Long arcs are flattened to fit.
        up = min(across, 12 + (size["arcs"] - 12) * (at - to) / max(longest, wide / 2))
        dashes = ' stroke-dasharray="5 4"' if check == "relocated" else ""
        drawn.append(
            f'<path class="{check}" d="M{at:.1f} {foot:.1f}A{across:.1f} {up:.1f} 0 0 0 '
            f'{to:.1f} {foot:.1f}" fill="none" stroke="{colours[seat]}" '
            f'stroke-width="{size["line"]}"{dashes}/>'
        )
        drawn.append(
            f'<circle cx="{to:.1f}" cy="{foot:.1f}" r="{size["dot"]}" '
            f'fill="{colours[seat]}" stroke="{colours["ground"]}"/>'
        )
    return drawn + lost


def _key(left: float, y: float, colours: dict[str, str], checks: dict[str, int]) -> list[str]:
    """What the colours and the lines mean, naming only what is there to see."""
    parts = []
    for seat in SEATS:
        parts.append(
            f'<rect x="{left}" y="{y - 11}" width="12" height="12" rx="3" fill="{colours[seat]}"/>'
        )
        parts.append(_text(seat, left + 19, y, 15, colours["ink"]))
        left += 42 + 8 * len(seat)
    words = ["An arc runs from each pin back to the sentence it names."]
    if checks["relocated"]:
        words.append("dashed: relocated")
    if checks["unresolved"]:
        words.append("no arc: unresolved")
    parts.append(_text("   \u00b7   ".join(words), left + 10, y, 15, colours["dim"]))
    return parts


def _title(
    lines: list[str], x: float, y: float, size: float, colours: dict[str, str], lead: float
) -> list[str]:
    spans = "".join(
        f'<tspan x="{x:.1f}" dy="{lead if number else 0}">{_escaped(line)}</tspan>'
        for number, line in enumerate(lines)
    )
    return [
        f'<text class="motion" x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="600" '
        f'fill="{colours["ink"]}">{spans}</text>'
    ]


def _text(
    words: str,
    x: float,
    y: float,
    size: float,
    colour: str,
    anchor: str = "start",
    weight: int = 400,
) -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" '
        f'text-anchor="{anchor}" fill="{colour}">{_escaped(words)}</text>'
    )


def _escaped(words: str) -> str:
    """Words as an SVG file can hold them. It has no place for a control character."""
    return escape(_NOT_IN_A_FILE.sub("\ufffd", words))


def _wrapped(words: str, most: int) -> list[str]:
    """Lines of about `most` letters. No word is lost or broken."""
    lines = [""]
    for word in words.split():
        if lines[-1] and len(lines[-1]) + 1 + len(word) > most:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return lines


def _spoken(speech: dict[str, Any]) -> str:
    return "".join(part["text"] for part in speech["segments"])


def _words(text: str) -> int:
    return len(text.split())
