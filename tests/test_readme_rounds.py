"""The README reports the two rounds of returning questions. These work each figure out again
from the Book, the ruling files and the records, and look for it in the README."""

import hashlib
import io
import json

import pytest
from test_readme import ROOT, RULING_PASSAGE, flat_readme, readme_part, table

from cbc import precedent, pricing, ruling
from cbc.record import load

HEADING = "Does the house agree with itself?"
ROUNDS = {
    "Round one, in other words": ("sittings/round-1-", "other words"),
    "Round two, the other way round": ("sittings/round-2-", "turned round"),
}
# The questions by the case that opened each, in the docket's order, as the README words them.
QUESTIONS = {
    "case-001": "A good question teaches more than a good answer",
    "case-004": "The student owes more to the critic than to the admirer",
    "case-005": "One great work rather than many good ones",
    "case-006": "The rules of a game matter more than its players",
    "case-007": "A map should be trusted over a guide",
}
SAID = {True: "same", False: "other", None: "nothing"}
TURNED = {"for": "against", "against": "for", "neither": "neither"}


def the_book():
    # Read here and not with precedent.load, which conftest keeps away from the real Book.
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((ROOT / "book").glob("case-*.json"))
    ]


def entries():
    return {case["case"]: precedent.entry_of(case) for case in the_book()}


def returned(prefix):
    """The sittings of one round, as the Book compares each with the ruling it came back to."""
    book = entries()
    return [
        row
        for row in precedent.returns(the_book())
        if book[row["case"]]["record"]["file"].startswith(prefix)
    ]


def both_rounds():
    return [row for prefix, _ in ROUNDS.values() for row in returned(prefix)]


def shown(rows, handed):
    return [row for row in rows if row["handed"] is handed]


def same_way(rows):
    settled = [row["same_way"] for row in rows if row["same_way"] is not None]
    return f"{sum(settled)} of {len(settled)}"


def sides(case):
    """The side each speaker argued, by the judge's reading, which was the same all three times."""
    made = ruling.load(ROOT / entries()[case]["ruling"]["file"])["rulings"]
    readings = [
        {speaker: sheet["stance"] for speaker, sheet in ruling.opened(one)["seats"].items()}
        for one in made
    ]
    assert len(readings) == 3 and readings[0] == readings[1] == readings[2], case
    return list(readings[0].values())


def report():
    return " ".join(readme_part(HEADING).split())


def bold_off(text):
    return text.replace("**", "")


def asked_as_written():
    """The debates on the five questions, on the rounds' own model, before any was a denial."""
    return [*QUESTIONS, *(row["case"] for row in returned(ROUNDS["Round one, in other words"][0]))]


def rows_of(first_cell):
    """The rows of the one table in the report whose first heading is this."""
    tables = [part for part in readme_part(HEADING).split("\n\n") if part.startswith("|")]
    (found,) = [part for part in tables if part.startswith(f"| {first_cell} |")]
    return table(found)


def test_every_round_was_whole_and_held_in_pairs():
    for prefix, way in ROUNDS.values():
        rows = returned(prefix)
        assert [row["handed"] for row in rows] == [False, True] * 5
        assert {row["way"] for row in rows} == {way}
        pasts = [row["past"] for row in rows]
        assert pasts[::2] == pasts[1::2]  # both sittings of a pair met the same ruling


def test_the_counts_in_the_readme_are_what_the_book_holds():
    columns, rows = rows_of("The house ruled the same way")
    assert columns == ["The house ruled the same way", "Not shown its past ruling", "Shown it"]
    held = {name: returned(prefix) for name, (prefix, _) in ROUNDS.items()}
    held["Both rounds"] = both_rounds()
    expected = {
        name: [same_way(shown(round_, handed)) for handed in (False, True)]
        for name, round_ in held.items()
    }
    expected["Settled nothing, so in no count"] = [
        str([row["same_way"] for row in shown(both_rounds(), handed)].count(None))
        for handed in (False, True)
    ]
    assert rows == expected
    without, with_it = expected["Both rounds"]
    assert (
        f"Not shown its past ruling, the house ruled the same way in {without} sittings. "
        f"Shown it, in {with_it}. I can see no difference there, and with so few sittings only "
        "a large one would show. | The question, in short |"
    ) in bold_off(report())
    assert sum(map(int, expected["Settled nothing, so in no count"])) == 3
    plan = " ".join((ROOT / "docs/hosted-plan.md").read_text(encoding="utf-8").split())
    assert (
        f"the house ruled the same way in {without} debates that were not shown its past ruling, "
        f"and in {with_it} that were. Three more settled nothing."
    ) in plan


def test_the_readme_says_which_debate_of_a_pair_came_first():
    assert (
        "Each time the question was argued twice: first by speakers who were not shown the "
        "house's past ruling, then by speakers who were."
    ) in report()
    for prefix, _ in ROUNDS.values():
        began = [
            load(ROOT / entries()[row["case"]]["record"]["file"])["started"]
            for row in returned(prefix)
        ]
        assert began == sorted(began)


def test_the_readme_says_why_three_debates_settled_nothing():
    named = []
    for row in both_rounds():
        if row["same_way"] is None:
            made = ruling.load(ROOT / entries()[row["case"]]["ruling"]["file"])["rulings"]
            opened = [ruling.opened(one) for one in made]
            named.append(
                sorted({(one["winner"], one["seats"][one["winner"]]["stance"]) for one in opened})
            )
    split = [who for who in named if len({speaker for speaker, _ in who}) > 1]
    assert (len(named), len(split)) == (3, 2)
    assert [who for who in named if who not in split] == [[("Broad", "neither")]]
    assert (
        "Three debates settled nothing. In two of them the judge did not name the same speaker "
        "all three times. In the third it named Broad every time, and Broad had argued neither "
        "side."
    ) in report()


def test_the_table_of_questions_in_the_readme_is_what_the_book_holds():
    book = entries()
    columns, rows = rows_of("The question, in short")
    assert columns == [
        "The question, in short",
        "First ruling",
        "Round one, not shown",
        "Round one, shown",
        "Round two, not shown",
        "Round two, shown",
    ]
    expected = {}
    for first, words in QUESTIONS.items():
        back = [row for row in both_rounds() if book[row["case"]]["question"] == first]
        expected[words] = [book[first]["holds"], *(SAID[row["same_way"]] for row in back)]
    assert rows == expected
    docket = (ROOT / "docket" / "motions.md").read_text(encoding="utf-8")
    assert all(book[first]["motion"] in docket for first in QUESTIONS)


def test_the_readme_names_what_is_in_neither_count():
    book = entries()
    assert book["case-003"]["holds"] is None
    assert book["case-003"]["table"] is None
    made = ruling.load(ROOT / book["case-003"]["ruling"]["file"])["rulings"]
    read = [one["seats"][one["winner"]]["stance"] for one in map(ruling.opened, made)]
    assert f"the judge read the named speaker's side as {', then '.join(read)}, so" in report()
    assert book["case-003"]["motion"].rstrip(".") in report()
    assert not [row for row in both_rounds() if book[row["case"]]["question"] == "case-003"]
    assert precedent.held_before(the_book()) == ["case-002"]
    assert "The first Fable sitting is in no count either" in report()


def test_the_readme_says_where_the_speakers_settled_the_side():
    settled = [row["case"] for row in both_rounds() if row["same_way"] is not None]
    one_side = [case for case in settled if len(set(sides(case)) - {"neither"}) == 1]
    assert (
        f"In {len(one_side)} of the {len(settled)} debates that settled something, every speaker "
        "who took a side took the same one. The judge can only name a speaker, so, with the sides "
        "read that way, those debates could not have gone to the other side."
    ) in report()


def test_the_readme_counts_the_sides_taken_on_the_denials():
    book = entries()
    denials = [row["case"] for row in returned("sittings/round-2-")]
    argued = [side for case in denials for side in sides(case)]
    ruled = [book[case]["holds"] for case in denials]
    plain = [side for case in asked_as_written() for side in sides(case)]
    assert (
        "The speakers mostly argued against the denials. They did so in "
        f"{argued.count('against')} of {len(argued)} places (three speakers in each of "
        f"{len(denials)} debates), and the house ruled against the "
        f"denial in {ruled.count('against')} of {len(ruled)} debates. On the same five questions "
        "put straight or in other words, the same model's speakers argued against the motion in "
        f"{plain.count('against')} of {len(plain)}."
    ) in bold_off(report())


def test_the_map_is_the_only_question_argued_against_both_ways():
    book = entries()
    denials = [row["case"] for row in returned("sittings/round-2-")]
    both_ways = []
    for first in QUESTIONS:
        ways = [
            [side for case in cases if book[case]["question"] == first for side in sides(case)]
            for cases in (asked_as_written(), denials)
        ]
        if all(way.count("against") * 2 > len(way) for way in ways):
            both_ways.append(first)
    assert both_ways == ["case-007"]
    assert "The map is the extreme case." in report()


def test_the_readme_counts_who_trusted_the_map():
    book = entries()
    held = [*asked_as_written(), *(row["case"] for row in returned("sittings/round-2-"))]
    on_it = [case for case in held if book[case]["question"] == "case-007"]
    asked = [side for case in on_it if not book[case]["turned"] for side in sides(case)]
    denied = [side for case in on_it if book[case]["turned"] for side in sides(case)]
    assert (
        f"They argued against trusting a map over a guide in {asked.count('against')} places "
        f"of {len(asked)}, and then against denying it in {denied.count('against')} of "
        f"{len(denied)}."
    ) in report()


TANGLED = {
    "case-018": ("neither teaches more", "neither teaches more", "grants the motion"),
    "case-027": ("deny a motion", "deny a motion", "call to deny the motion"),
}


def test_the_readme_names_the_debates_that_voted_against_their_own_words():
    book = entries()
    handed = {row["case"]: row["handed"] for row in both_rounds()}
    told = {False: "with the past ruling not shown", True: "with the past ruling shown"}
    denials = [side for row in returned("sittings/round-2-") for side in sides(row["case"])]
    muddled = [side for case in TANGLED for side in sides(case)]
    assert (muddled.count("against"), denials.count("against")) == (6, 22)
    for case, words in TANGLED.items():
        made = ruling.load(ROOT / book[case]["ruling"]["file"])["rulings"]
        reasons = [ruling.opened(one)["deciding_reason"] for one in made]
        assert all(said in reason for said, reason in zip(words, reasons, strict=True)), case
        assert sides(case) == ["against"] * 3
        assert f'"{book[case]["motion"].rstrip(".")}", {told[handed[case]]}.' in report()
    assert "The judge remarked on it in all three rulings on each." in report()
    assert (
        "Six of the 22 places, and three of the map's five, come from the two muddled debates "
        "below. In the other map debate, the judge said the same of one of the three speakers."
    ) in report()
    made = ruling.load(ROOT / book["case-026"]["ruling"]["file"])["rulings"]
    sheets = [one["seats"]["Omnibus"] for one in map(ruling.opened, made)]
    assert [sheet["stance"] for sheet in sheets] == ["against"] * 3
    assert all(
        "that a map should be trusted" in sheet["reasoning"]["reason"] for sheet in sheets[:2]
    )
    assert "sits more easily with denying" in sheets[2]["reasoning"]["reason"]
    # The third: the judge says it of the named speaker alone, on that speaker's own sheet.
    made = ruling.load(ROOT / book["case-024"]["ruling"]["file"])["rulings"]
    sheets = [
        one["seats"][one["winner"]]["reasoning"]["reason"] for one in map(ruling.opened, made)
    ]
    words = ("close to the motion it opposes", "which fits a motion", "which fits the motion's")
    assert all(said in sheet for said, sheet in zip(words, sheets, strict=True))
    assert (book["case-024"]["question"], handed["case-024"]) == ("case-006", False)
    assert (
        "In a third, on the rules of a game with the past ruling not shown, the judge said "
        "something milder of the speaker it named, again in all three rulings: that some of its "
        "remarks suggested equal weight, which fits the motion it opposed."
    ) in report()


def test_the_judges_reason_in_the_report_is_what_its_file_prints():
    ((path, passage),) = RULING_PASSAGE.findall(readme_part(HEADING))
    assert path == entries()["case-027"]["ruling"]["file"]
    out = io.StringIO()
    ruling.show(ruling.load(ROOT / path), out)
    assert passage in out.getvalue()
    assert passage.startswith("The judge's deciding reason for ")
    assert out.getvalue().split(passage)[1].startswith("\n\n")


@pytest.fixture
def prices(monkeypatch):
    # The prices on the days of the two rounds: a later price list doesn't change what was spent.
    haiku = pricing.Price(input=0.10, output=0.50, cache_write=0.125, cache_read=0.01)
    opus = pricing.Price(input=4.0, output=20.0, cache_write=5.0, cache_read=0.20)
    monkeypatch.setitem(pricing.PRICES, "claude-haiku-5-5", haiku)
    monkeypatch.setitem(pricing.PRICES, "claude-opus-5-6", opus)


def test_the_readme_says_what_the_two_rounds_cost_and_who_spoke(prices):
    book, spent = entries(), 0.0
    for row in both_rounds():
        entry = book[row["case"]]
        record = load(ROOT / entry["record"]["file"])
        assert entry["record"]["speakers"] == ["claude-haiku-5-5"]
        assert (entry["judge"]["model"], entry["judge"]["effort"]) == ("claude-opus-5-6", "high")
        for asked in (
            pricing.sitting_cost(record["speeches"]),
            ruling.cost(ruling.load(ROOT / entry["ruling"]["file"])),
        ):
            cost, unpriced = asked
            assert unpriced == 0
            spent += cost
    assert f"about ${spent:.2f}" in report()
    assert (
        "Claude Haiku 5.5 spoke in all twenty debates and Claude Opus 5.6 judged them."
    ) in report()


def test_the_readme_says_no_speech_was_declined():
    for entry in entries().values():
        record = load(ROOT / entry["record"]["file"])
        assert {speech["state"] for speech in record["speeches"]} == {"delivered"}
    assert "No speech in the sittings kept here so far was declined" in flat_readme()


def test_the_readme_counts_the_rulings_that_survived_the_swap():
    names = ["first-sitting-haiku-5-5", "first-sitting-fable-5-2"]
    names += [f"opening-{number}-haiku-5-5" for number in range(2, 7)]
    for name in names:
        made = ruling.load(ROOT / "rulings" / f"{name}.claude-opus-5-6.json")["rulings"]
        assert len({ruling.opened(one)["winner"] for one in made}) == 1
    alike = 0
    for row in both_rounds():
        made = ruling.load(ROOT / entries()[row["case"]]["ruling"]["file"])["rulings"]
        alike += len({ruling.opened(one)["winner"] for one in made}) == 1
    # The whole paragraph, so that nothing can be added to it unseen.
    assert (
        "Five more sittings, on the docket's other five motions, have been judged since. In all "
        "seven, the judge named the same speaker all three times. In the twenty debates held "
        f"after those, it did so in {alike}."
    ) in (ROOT / "README.md").read_text(encoding="utf-8").split("\n\n")


def test_the_readme_says_which_sittings_the_tally_counts():
    docket = (ROOT / "docket" / "motions.md").read_text(encoding="utf-8")
    book = entries()
    assert all(book[f"case-00{number}"]["motion"] in docket for number in range(1, 8))
    assert not any(book[row["case"]]["motion"] in docket for row in both_rounds())
    assert (
        "count what the rulings show, over every judged sitting on one of the docket's motions:"
    ) in flat_readme()


def test_the_older_parts_of_the_readme_are_up_to_date():
    # A sitting committed later must not turn this red, so nothing here lists a folder.
    assert "Every sitting in `sittings/` but the hosted ones is already judged" in flat_readme()
    for read in ("first-sitting-haiku-5-5", "first-sitting-fable-5-2"):
        assert (ROOT / "rulings" / f"{read}.read.md").is_file()
    assert "I have checked the judge against my own reading on two sittings only" in flat_readme()
    assert "**Twenty returning debates on five questions are few**" in flat_readme()


@pytest.mark.parametrize(
    "warning",
    [
        "I noticed these after the results were in, so they are leads to test and not findings.",
        "Which side a speaker took is the judge's reading.",
        "The speakers choose their own sides, so chance is not one half.",
        "Both debates of a pair, and both rounds of a question, meet rulings on the same question.",
        "It may be easier or harder to speak for, so round two can differ from round one by its "
        "wording alone.",
        "That two motions ask one question is my own reading, fixed in the plan.",
        "So a difference could have come from the speakers, from the judge or from the longer "
        "request.",
        "Ruling the same way is not being right, and the facts in these debates have not been "
        "looked up.",
    ],
)
def test_the_report_keeps_its_warnings(warning):
    assert warning in bold_off(report())


@pytest.mark.parametrize(
    "gone",
    [
        "So far I have had two sittings judged",
        "is not known yet",
        "no round is finished",
        "The motions waiting to be argued",
        "**The docket's questions asked again in other words**",
        "Both sittings in this repository are already judged",
        "overturned it.",
        "What moved the rulings",
        "Counted by their words",
    ],
)
def test_the_readme_no_longer_says_what_was_true_before_the_rounds(gone):
    assert gone not in flat_readme()


def test_the_report_gives_no_percentage():
    # With fewer than ten sittings in a count, the plan gives the count alone.
    assert "%" not in report() and "percent" not in report()


def test_the_report_is_worded_as_it_was_read():
    # The tests above check what can be worked out. This one sees any other change of words.
    assert hashlib.md5(report().encode()).hexdigest() == "dbc90460672d95dc7cb87af183af6141", (
        "The report's words have changed. Read it against the files again, then put this sum here."
    )
