"""The README's report on the six hosted sittings, built from their records and nothing else.

The sentence it opens with was written in docs/hosted-plan.md before the first of the six was
held. The counts choose which of the three it is."""

import re
from pathlib import Path

from cbc import printer, stage
from cbc.pointers import at_another_speaker
from cbc.record import load, paper_sentences, pins_of

ROOT = Path(__file__).resolve().parents[1]
SITTINGS = [f"sittings/hosted-{number}-haiku-5-5.json" for number in range(1, 7)]
ENDS = "<!-- the report ends here -->"
REPORT = "I have spoken."
DRAWN = {"docs/images/six-hosted.svg": False, "docs/images/six-hosted-dark.svg": True}
PICTURE = """<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/six-hosted-dark.svg">
  <img alt="The six hosted debates, drawn. Arcs run from each speech back to the sentences it \
points at." src="docs/images/six-hosted.svg">
</picture>

*Each bar is one debate, with its speeches from left to right, each as wide as its words. Every \
arc runs from a pointer back to the sentence it names."""


def answers():
    """The three sentences of the plan, in its order: all exact, nearly all, and fewer."""
    plan = (ROOT / "docs/hosted-plan.md").read_text(encoding="utf-8")
    part = plan.split("## What I will say")[1].split("\n## ")[0]
    found = re.findall(r'^- \*\*.+?:\*\* "(.+)"$', part, re.M)
    assert len(found) == 3
    return found


def answer(exact, every):
    if not every:
        return "No speaker pointed at another speaker's words."
    lost = every - exact
    return answers()[0 if lost == 0 else 1 if lost * 20 <= every else 2]


def not_exact(records):
    """Each pointer at another speaker's words that is not exact, as its speaker wrote it."""
    lines = []
    for number, record in enumerate(records, start=1):
        for speech, marks in zip(record["speeches"], record["hosted"]["marks"], strict=True):
            for mark, pin in zip(marks, pins_of(speech), strict=True):
                if pin["check"] == "exact" or not at_another_speaker(mark, record, speech["n"]):
                    continue
                named = re.match(r"\s*(\d+)\.(\d+)", mark)
                paper, sentence = map(int, named.groups()) if named else (0, 0)
                there = paper_sentences(record, paper) if 0 < paper < speech["n"] else []
                beside = (
                    f'The sentence it named: "{there[sentence - 1]}"'
                    if 0 < sentence <= len(there)
                    else "It named no sentence that was there."
                )
                lines.append(
                    f"- Sitting {number}, {speech['seat']}'s {speech['round']}, "
                    f"**{pin['check']}**: `[[{mark}]]`. {beside}"
                )
    return lines


def times(n):
    return "once" if n == 1 else f"{n} times"


def left_outside(n):
    """What the report says of the numbers like a pointer's that nothing checked."""
    if not n:
        return "No number like a pointer's stood outside the brackets, so none went unchecked."
    if n == 1:
        return "One more number like a pointer's stood outside the brackets and was not checked."
    return f"Another {n} numbers like a pointer's stood outside the brackets and were not checked."


def listed(names):
    *first, last = map(str, names)
    return f"{', '.join(first)} and {last}" if first else last


def by_sitting(rows, kind):
    """A count of pointers, sitting by sitting: the exact ones, and each other kind there is."""
    checks = [
        check
        for check in rows[0][kind]
        if check == "exact" or any(row[kind][check] for row in rows)
    ]
    return "; ".join(f"{listed(row[kind][check] for row in rows)} {check}" for check in checks)


def speeches_of(records, those):
    """Speeches by speaker, round and sitting: `those` gives their numbers in a record."""
    return [
        f"{speech['seat']}'s {speech['round']} in sitting {number}"
        for number, record in enumerate(records, start=1)
        for speech in record["speeches"]
        if speech["n"] in those(record)
    ]


def asked_again(records):
    return speeches_of(records, lambda one: {at["speech"] for at in one["hosted"]["asked_again"]})


def ends_with_its_report(records):
    """What the report says of speeches whose last sentence is the report to the usher."""
    ends = speeches_of(
        records,
        lambda one: {
            speech["n"] for speech in one["speeches"] if speech["sentences"][-1:] == [REPORT]
        },
    )
    if not ends:
        return ""
    return (
        f' {"One speech ends" if len(ends) == 1 else f"{len(ends)} speeches end"} with "{REPORT}", '
        f"the report that the fixed words say is no part of a speech: {listed(ends)}."
    )


def how_it_went(held, names=()):
    """What the report says of speeches asked for again, of waits, and of the usher's own words."""
    again = held["made"] + held["declined"] - held["asked once"]
    asked = {0: "No speech was", 1: "One speech was"}.get(again, f"{again} speeches were")
    which = f": {listed(names)}" if names else ""
    waits, added = held["told to wait"], held["added"]
    told = f"A speaker was told to wait {times(waits)}" if waits else "No speaker was told to wait"
    usher = f"added words of its own {times(added)}" if added else "added no words of its own"
    return f"{asked} asked for more than once{which}. {told}, and the usher {usher}."


def report(records):
    rows = [stage._row(name, record) for name, record in zip(SITTINGS, records, strict=True)]
    six = stage._together(rows)
    exact, every = six["at others"]["exact"], sum(six["at others"].values())
    table = [
        "| | The motion | Exact | Relocated | Unresolved | Not checked | Cost | Local cost |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for number, row in enumerate([*rows, six], start=1):
        counts = [*row["at others"].values(), row["numbers left"]]
        cents = "not counted" if row["cents"] is None else printer.counted(row["cents"], "cent")
        if row["estimate"] is not None:
            cents += f", about {row['estimate'] * 100:.1f} by the tokens"
        local = f"about {row['local'] * 100:.1f} cents"
        cells = [str(number), row.get("motion", ""), *map(str, counts), cents, local]
        if row is six:
            cells = ["", "**All six**", *(f"**{one}**" for one in cells[2:])]
        table.append("| " + " | ".join(cells) + " |")
    rest = six["at the rest"]
    others = not_exact(records)
    listed = (
        ["Every one that was not exact, as its speaker wrote it:", "\n".join(others)]
        if others
        else []
    )
    return "\n\n".join(
        [
            f"**{answer(exact, every)}**",
            f"In six debates on Claude Haiku 5.5, the speakers wrote {every} pointers at another "
            f"speaker's words: {exact} exact, {six['at others']['relocated']} relocated and "
            f"{six['at others']['unresolved']} unresolved. {left_outside(six['numbers left'])} The "
            "sentence at the top is one of three that I [wrote down before the first of the six "
            "was held](docs/hosted-plan.md#what-i-will-say), and the count chose it.",
            f"{PICTURE} It shows all {every + sum(rest.values())} pointers, with the "
            f"{sum(rest.values())} at the motion or at the speaker's own words among them.*",
            "\n".join(table),
            '"Not checked" is how many numbers like a pointer\'s stood outside the brackets. The '
            "cost is Anthropic's own count, in whole cents, with the usher and the running time in "
            "it. Beside it is an estimate from the tokens and that time. The local cost is the "
            "program's estimate for the sitting on the same motion held from my own machine, which "
            "had only its speeches to pay for.",
            f"Pointers at the motion or at the speaker's own words stand apart, because they quote "
            f"no opponent: {rest['exact']} exact, {rest['relocated']} relocated and "
            f"{rest['unresolved']} unresolved (sitting by sitting, "
            f"{by_sitting(rows, 'at the rest')}). The records hold {six['made']} of {six['of']} "
            f"speeches, and the speakers declined {six['declined'] or 'none'}. One of them is only "
            "a note, because [my program missed the speech that came after it]"
            f"(#one-speech-my-program-missed).{ends_with_its_report(records)} "
            f"{how_it_went(six, asked_again(records))}",
            *listed,
            ENDS,
        ]
    )


def missed():
    """The note that stands in the fifth record as Broad's opening, and the opening itself."""
    page = (ROOT / "docs/hosted-5-left-out.md").read_text(encoding="utf-8")
    note, opening = re.findall(r"^> (.+)$", page, re.M)
    return note, opening


def six():
    return [load(ROOT / name) for name in SITTINGS]
