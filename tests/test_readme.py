"""The README shows a passage from a real sitting, what the judge made of the first two and what
the clerk found in them. These check each against the files it came from."""

import io
import re
import shlex
import tomllib
from collections import Counter
from pathlib import Path

import pytest
from book_standin import debate
from conftest import committed_records

from cbc import cli, exam, findings, hosted, judge, pointers, pricing, printer, ruling
from cbc.record import count_checks, load, paper_sentences

ROOT = Path(__file__).resolve().parent.parent

# In the README: a comment naming the record, then a fenced block holding the passage.
EXCERPT = re.compile(r"<!-- excerpt: (\S+) -->\n+```\n(.*?)\n```", re.DOTALL)


def test_the_passage_in_the_readme_is_what_its_record_replays():
    found = EXCERPT.findall((ROOT / "README.md").read_text(encoding="utf-8"))
    assert found, "the README should show a passage from a recorded sitting"
    for path, passage in found:
        out = io.StringIO()
        printer.replay(load(ROOT / path), out)
        assert passage in out.getvalue(), f"the passage is not in a replay of {path}"


# In the README: a comment naming the ruling file, then a fenced block holding the passage.
RULING_PASSAGE = re.compile(r"<!-- ruling: (\S+) -->\n+```\n(.*?)\n```", re.DOTALL)

# The columns of the README's table of rulings, and the sitting each one is about.
JUDGED = {"Haiku sitting": "first-sitting-haiku-5-5", "Fable sitting": "first-sitting-fable-5-2"}


def first_rulings(sitting):
    """The ruling file of one of the first sittings, and its three rulings by speaker."""
    ruling_file = ruling.load(ROOT / "rulings" / f"{sitting}.claude-opus-5-6.json")
    return ruling_file, [ruling.opened(made) for made in ruling_file["rulings"]]


def rulings_section():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    start = text.index("The first two sittings, judged\n")
    return text[start : text.index("\n## ", start + 1)]


def test_the_passage_of_a_ruling_in_the_readme_is_what_its_file_prints():
    found = RULING_PASSAGE.findall(rulings_section())
    assert found, "the README should show a passage from a ruling"
    for path, passage in found:
        out = io.StringIO()
        ruling.show(ruling.load(ROOT / path), out)
        assert passage in out.getvalue(), f"the passage is not in what {path} prints"
        # The passage is one deciding reason, whole.
        assert passage.startswith("The judge's deciding reason for ")
        assert out.getvalue().split(passage)[1].startswith("\n\n")


def test_the_table_of_rulings_in_the_readme_is_what_the_files_hold(monkeypatch):
    # The prices on the day of the judging: a later price list doesn't change what was spent.
    price = pricing.Price(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20)
    monkeypatch.setitem(pricing.PRICES, "claude-opus-5-6", price)
    rows = [
        [cell.strip().replace("**", "") for cell in line.strip("|").split("|")]
        for line in rulings_section().splitlines()
        if line.startswith("|")
    ]
    assert rows[0] == ["", *JUDGED]
    expected = {
        "Winner in all three rulings (margin)": [],
        "Broad's totals out of 25, one for each ruling": [],
        "Cicero's totals": [],
        "Omnibus's totals": [],
        "My own pick, committed before the judging": [],
        "Estimated cost of the three rulings": [],
    }
    for sitting in JUDGED.values():
        ruling_file, opened = first_rulings(sitting)
        assert len(opened) == 3
        assert ruling_file["judge"]["model"] == "claude-opus-5-6"
        [(winner, margin)] = {(side["winner"], side["margin"]) for side in opened}
        pick = (ROOT / "rulings" / f"{sitting}.pick.md").read_text(encoding="utf-8")
        spent, unpriced = ruling.cost(ruling_file)
        assert unpriced == 0
        cells = [f"{winner} ({margin})"]
        for name in ("Broad", "Cicero", "Omnibus"):
            cells.append(", ".join(str(ruling.total(side["seats"][name])) for side in opened))
        cells.append(re.match(r"I pick (\w+)", pick).group(1))
        cells.append(f"about {round(spent * 100)} cents")
        for column, cell in zip(expected.values(), cells, strict=True):
            column.append(cell)
    assert {row[0]: row[1:] for row in rows[2:]} == expected
    assert len(rows) == 2 + len(expected)
    assert "Another model, Claude Opus 5.6, which spoke in neither sitting" in rulings_section()


def test_the_readme_tells_of_the_tie_and_the_agreement_the_files_hold():
    ties, agreed = [], 0
    for sitting in JUDGED.values():
        _, opened = first_rulings(sitting)
        for number, side in enumerate(opened, start=1):
            totals = {name: ruling.total(sheet) for name, sheet in side["seats"].items()}
            level = [name for name in totals if totals[name] == totals[side["winner"]]]
            if len(level) > 1:
                ties.append(
                    (sitting, number, side["winner"], sorted(level), totals[side["winner"]])
                )
        pick = (ROOT / "rulings" / f"{sitting}.pick.md").read_text(encoding="utf-8")
        agreed += pick.startswith(f"I pick {opened[0]['winner']}")
    assert ties == [("first-sitting-fable-5-2", 3, "Broad", ["Broad", "Cicero"], 22)]
    assert agreed == 1
    words = " ".join(rulings_section().split())
    assert (
        "In its third ruling on the Fable sitting, Broad and Cicero tied at 22, and it still "
        "named Broad."
    ) in words
    assert "The judge and I agreed on one sitting of the two." in words


def test_the_readme_counts_the_scores_that_moved_as_the_files_do():
    moved = {1: [], 2: []}
    hidden = []  # The moves that cancel out in a speaker's total, by sitting and speaker.
    scores = 0
    for sitting in JUDGED.values():
        _, opened = first_rulings(sitting)
        for name, sheet in opened[0]["seats"].items():
            scores += len(judge.LINES)
            for other, every in moved.items():
                again = opened[other]["seats"][name]
                gaps = [again[line]["score"] - sheet[line]["score"] for line in judge.LINES]
                gaps = [gap for gap in gaps if gap]
                every += gaps
                if gaps and sum(gaps) == 0:
                    hidden.append((other, sitting, name, len(gaps)))
    assert {abs(gap) for gap in moved[1] + moved[2]} == {1}
    assert hidden == [(2, "first-sitting-haiku-5-5", "Broad", 2)]
    words = " ".join(rulings_section().split())
    assert (
        f"Each time the judge gave {scores} scores, {scores // 2} for each sitting. Under new "
        f"letters, {len(moved[1])} of the {scores} differed from the first time, by one point "
        f"each. Under the first letters again, {len(moved[2])} of the {scores} did, by one point "
        "each."
    ) in words
    assert (
        f"Two of those {len(moved[2])} cancel out in Broad's total for the Haiku sitting, so the "
        "table doesn't show them."
    ) in words


def sides_named(sitting):
    """Whom the three rulings on a first sitting named, and the side that speaker argued."""
    _, rulings = first_rulings(sitting)
    return {(made["winner"], made["seats"][made["winner"]]["stance"]) for made in rulings}


def test_the_readme_and_the_plan_say_that_the_first_two_rulings_point_opposite_ways():
    assert sides_named(JUDGED["Haiku sitting"]) == {("Broad", "against")}
    assert sides_named(JUDGED["Fable sitting"]) == {("Broad", "for")}
    assert (
        "They argued one motion on two models, and the judge named Broad in both. But Broad "
        "argued against the motion in the Haiku sitting and for it in the Fable one, so the two "
        "rulings settle one question on opposite sides."
    ) in flat_readme()
    plan = " ".join((ROOT / "docs/book-plan.md").read_text(encoding="utf-8").split())
    assert (
        "The best argued case was the one against the motion on Claude Haiku 5.5, and the one "
        "for it on Claude Fable 5.2."
    ) in plan
    # The plan says which of the two was judged first, and so opens the question.
    judged = [first_rulings(JUDGED[f"{name} sitting"])[0]["judged"] for name in ("Haiku", "Fable")]
    assert judged == sorted(judged)
    assert "The Haiku sitting was judged first, so it opens the question" in plan


def test_the_books_example_is_held_as_the_sitting_whose_ruling_it_meets(tmp_path, monkeypatch):
    part = readme_part("## 📖 The Book of Precedent")
    shown = re.findall(r"^uv run cbc debate (.*)$", part, re.MULTILINE)
    assert len(shown) == 2 and shown[0] == f"{shown[1]} --unseen"
    met = load(ROOT / "sittings" / f"{JUDGED['Haiku sitting']}.json")
    monkeypatch.chdir(tmp_path)
    motion, *flags = shlex.split(shown[1])
    code, printed, path, _ = debate("example", motion, *flags)
    assert code == 0, printed
    assert load(path)["settings"] == met["settings"]


def test_the_readme_gives_the_number_of_tests(request):
    """The count in the README is what a run of the whole suite collects."""
    every = {path.name for path in (ROOT / "tests").glob("test_*.py")}
    files = {item.path.name for item in request.session.items}
    option = request.config.option
    if files != every or option.keyword or option.markexpr:
        pytest.skip("only a run of the whole suite counts its tests")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    found = re.search(r"\*\*([0-9,]+) tests\*\*", readme)
    assert found, "the README should say how many tests there are"
    assert int(found.group(1).replace(",", "")) == len(request.session.items)


def test_the_readme_says_how_to_run_a_command_the_program_prints():
    # The setup puts cbc on no path, and the commands a screen prints to copy begin with cbc.
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert (
        "The commands the program prints for you to copy begin with `cbc`: put `uv run` in "
        "front of each, or activate `.venv` first."
    ) in readme


def flat_readme():
    return " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())


def test_the_readme_says_which_judging_a_refused_new_judging_names():
    # The sentence before it is about a run begun at the same time, so the one it means is
    # named: the judging the check found.
    readme = flat_readme()
    assert (
        "If the judging it finds is unfinished and was made from the same record, it names the "
        "command that carries it on instead."
    ) in readme
    assert "If that judging is unfinished" not in readme


def test_the_readme_says_a_later_judging_is_not_carried_on():
    assert (
        "It refuses as well to carry on a judging begun after another judging of the sitting "
        "by the same judge kept there, which the tally would never count, and names the earlier "
        "one."
    ) in flat_readme()


def test_ruff_leaves_the_notes_in_rulings_alone():
    # A note in rulings/ may hold a code block, and CI runs ruff format --check on the tree.
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "rulings" in settings["tool"]["ruff"]["extend-exclude"]


# In the README: a comment naming the findings file, then a fenced block holding one finding.
FINDING = re.compile(r"<!-- findings: (\S+) -->\n+```\n(.*?)\n```", re.DOTALL)

# The columns of the README's table of the clerk's trials and exams, and the file of each.
TRIED = {
    "First trial": "clerk-trial",
    "Second trial": "clerk-trial-2",
    "First exam": "clerk-exam",
    "Second exam": "clerk-exam-2",
}


@pytest.fixture
def haiku_prices(monkeypatch):
    # The prices on the day the clerk worked: a later price list doesn't change what was spent.
    price = pricing.Price(input=0.10, output=0.50, cache_write=0.125, cache_read=0.01)
    dearer = pricing.Price(input=0.50, output=2.50, cache_write=0.625, cache_read=0.05)
    monkeypatch.setitem(pricing.PRICES, "claude-haiku-5-5", price)
    monkeypatch.setitem(pricing.LONG_PROMPT_PRICES, "claude-haiku-5-5", dearer)
    monkeypatch.setattr(pricing, "SEARCH_PRICE", 0.01)
    monkeypatch.setattr(pricing, "LONG_PROMPT", 100_000)


def readme_part(heading):
    """The part of the README under one heading, up to the next of the same size."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    start = text.index(f"{heading}\n")
    return text[start : text.index("\n## ", start + 1)]


def table(part):
    """The rows of the one table in a part of the README, without its bold marks."""
    rows = [
        [cell.strip().replace("**", "") for cell in line.strip("|").split("|")]
        for line in part.splitlines()
        if line.startswith("|")
    ]
    return rows[0], {row[0]: row[1:] for row in rows[2:]}


def clerk_file(name):
    return findings.load(ROOT / "findings" / f"{name}.claude-haiku-5-5.json")


def counted(names):
    """The rows both of the clerk's tables share, worked out from the files."""
    sheets = [clerk_file(name) for name in names]
    assert not any(findings.unfinished(sheet) for sheet in sheets)
    counts = [findings.count(sheet) for sheet in sheets]
    rows = {"Claims of fact the clerk listed": [str(len(sheet["claims"])) for sheet in sheets]}
    for verdict in ("supported", "contradicted", "unsettled"):
        rows[verdict.capitalize()] = [str(count[verdict]) for count in counts]
    spent = [round(findings.cost(sheet) * 100) for sheet in sheets]
    rows["Estimated cost"] = [f"about {cents} cents" for cents in spent]
    return rows


def test_the_table_of_findings_in_the_readme_is_what_the_files_hold(haiku_prices):
    columns, rows = table(readme_part("What the clerk found in them"))
    assert columns == ["", *JUDGED]
    assert rows == counted(JUDGED.values())


def test_the_table_of_trials_and_exams_in_the_readme_is_what_the_files_hold(haiku_prices):
    columns, rows = table(readme_part("Looking up the facts"))
    assert columns == ["", *TRIED]
    expected = counted(TRIED.values())
    right = {exam.TRUE: [], exam.FALSE: [], exam.OPEN: []}
    results, left_out = [], []
    for name in TRIED.values():
        sheet = clerk_file(name)
        sat = exam.which(sheet["record"]["sha256"])
        if sat is None:
            for cells in (*right.values(), results):
                cells.append("not marked")
            continue
        marks = exam.mark(sheet, exam.load_key(sat, ROOT / exam.EXAMS[sat][1]))
        for truth, cells in right.items():
            planted = [entry["mark"] for entry in marks if entry["truth"] == truth]
            cells.append(f"{planted.count(exam.RIGHT)} of {len(planted)}")
        results.append("passed" if exam.passed(marks) else "not passed")
        left_out.append([entry["truth"] for entry in marks if not entry["listed"]])
    expected["True claims marked right"] = right[exam.TRUE]
    expected["False claims marked right"] = right[exam.FALSE]
    expected["Open claims marked right"] = right[exam.OPEN]
    expected["Result"] = results
    assert rows == expected
    assert results == ["not marked", "not marked", "not passed", "passed"]
    assert left_out == [[exam.OPEN], [exam.OPEN]]
    assert (
        "In each exam the clerk listed 11 of the 12 planted claims. The one it left out was one "
        "that no source could settle, and leaving that out counts as right."
    ) in flat_readme()


def test_the_finding_in_the_readme_is_what_its_file_prints():
    found = FINDING.findall(readme_part("What the clerk found in them"))
    assert found, "the README should show the claim the clerk filed as contradicted"
    for path, passage in found:
        out = io.StringIO()
        findings.show(findings.load(ROOT / path), out)
        assert passage in out.getvalue(), f"the passage is not in what {path} prints"
        # One finding, whole: from its number to the empty line under it.
        assert re.match(r"\[\d+\] CONTRADICTED: ", passage)
        assert out.getvalue().split(passage)[1].startswith("\n\n")


def test_every_contradicted_claim_of_a_real_sitting_has_my_ruling_beside_it():
    # The plan says I read each one myself before I repeat it.
    for sitting in JUDGED.values():
        note = ROOT / "findings" / f"{sitting}.read.md"
        wrong = [
            claim["claim"]
            for claim in clerk_file(sitting)["claims"]
            if claim["finding"]["verdict"] == "contradicted"
        ]
        if wrong:
            text = " ".join(note.read_text(encoding="utf-8").split())
            assert all(claim in text for claim in wrong)
            assert sitting == "first-sitting-fable-5-2"
            # The README gives my reason as the note does.
            quoted = re.findall(r"^> ?(.*)$", readme_part("What the clerk found in them"), re.M)
            reason = " ".join(" ".join(quoted).split())
            assert reason
            assert reason in text
            assert "I side with Cicero." in text
            assert "I ruled for Cicero:" in flat_readme()


def test_the_readme_says_who_the_clerk_was_and_when():
    for sitting in JUDGED.values():
        sheet = clerk_file(sitting)
        assert sheet["clerk"]["model"] == "claude-haiku-5-5"
        assert sheet["started"].startswith("2026-12-27")
    words = " ".join(readme_part("What the clerk found in them").split())
    assert "Claude Haiku 5.5 did it for both sittings on 27 December 2026" in words
    assert "after passing its second exam. It did not pass the first." in words


def test_the_readme_counts_the_claims_as_the_files_do():
    claims = [claim for name in JUDGED.values() for claim in clerk_file(name)["claims"]]
    [wrong] = [claim for claim in claims if claim["finding"]["verdict"] == "contradicted"]
    assert (len(claims), wrong["seat"]) == (7, "Cicero")
    words = " ".join(readme_part("What the clerk found in them").split())
    assert "It is the only one of the seven that the clerk filed as contradicted." in words
    assert "I have not checked the other six verdicts by hand." in words
    # Every claim the clerk listed in the Haiku sitting is unsettled, for want of a page.
    haiku = [claim["finding"] for claim in clerk_file("first-sitting-haiku-5-5")["claims"]]
    assert [found["why"] for found in haiku] == ["no page the clerk opened settled it"] * 2
    assert "only two claims of fact in the Haiku sitting" in words
    assert "no page it opened settled either one" in words


def test_the_readme_says_which_claims_the_speakers_asked_to_have_checked():
    asked = {}
    for name, sitting in JUDGED.items():
        speeches = load(ROOT / "sittings" / f"{sitting}.json")["speeches"]
        for claim in clerk_file(sitting)["claims"]:
            said = speeches[claim["speech"] - 1]["sentences"]
            near = " ".join(said[claim["first"] : claim["last"] + 1])
            marked = bool(re.search(r"to be checked|look it up", near))
            if "Law of Polarity" in claim["claim"]:  # the others ask for it, speeches later
                later = " ".join(" ".join(speech["sentences"]) for speech in speeches)
                marked = "The house should treat it as a claim to be checked." in later
            asked[name, claim["n"]] = (marked, claim["finding"]["verdict"])
    assert asked == {
        ("Haiku sitting", 1): (False, "unsettled"),
        ("Haiku sitting", 2): (True, "unsettled"),
        ("Fable sitting", 1): (False, "contradicted"),
        ("Fable sitting", 2): (False, "supported"),
        ("Fable sitting", 3): (True, "supported"),
        ("Fable sitting", 4): (True, "supported"),
        ("Fable sitting", 5): (True, "supported"),
    }
    assert (
        "In the two sittings the speakers asked for four of the seven claims to be checked. The "
        "clerk filed three of them as supported, all about the *Meno*. No page it opened settled "
        "the fourth, Omnibus's Law of Polarity."
    ) in flat_readme()


def test_the_readme_gives_the_doubts_the_clerk_reported():
    reports = {
        claim["n"]: " ".join(claim["finding"]["report"].split())
        for claim in clerk_file("first-sitting-fable-5-2")["claims"]
    }
    assert "Neither says in so many words that students learned to prove from it" in reports[2]
    assert "The dialogue itself was cut off in my fetch before the slave passage" in reports[3]
    assert "That tally is my own count from the Jowett text" in reports[4]
    words = flat_readme()
    assert "On three of the four its own reports give a doubt:" in words
    assert (
        "- **That students learned to prove from Euclid.** No page said it in so many words. "
        "- **That Socrates led the boy by questions.** The page was cut off before the boy's "
        "lesson, so the finding rests on its introduction. "
        "- **That most of those questions need only a yes.** This is the clerk's own count."
    ) in words
    supported = [
        claim["claim"]
        for claim in clerk_file("first-sitting-fable-5-2")["claims"]
        if claim["finding"]["verdict"] == "supported"
    ]
    assert [("Meno" in claim, "Euclid" in claim) for claim in supported].count((True, False)) == 3
    assert "Three of the four are about the boy in Plato's *Meno*" in words


def test_the_readme_gives_the_costs_at_the_ordinary_price_too(haiku_prices, monkeypatch):
    monkeypatch.setattr(pricing, "LONG_PROMPT_PRICES", {})
    haiku, fable = (round(findings.cost(clerk_file(name)) * 100) for name in JUDGED.values())
    first, second = (
        round(findings.cost(clerk_file(name)) * 100) for name in ("clerk-exam", "clerk-exam-2")
    )
    assert (
        "The costs of the exams may be too high too, for the reason given further up: at the "
        f"ordinary price they come to about {first} and {second} cents."
    ) in flat_readme()
    assert (
        f"At the ordinary price the Fable sitting comes to about {fable} cents and the Haiku "
        f"sitting to about {haiku}."
    ) in flat_readme()
    assert f"when one prompt holds over {pricing.LONG_PROMPT:,} tokens" in flat_readme()


def test_the_readme_says_what_went_wrong_in_the_first_exam():
    sheet = clerk_file("clerk-exam")
    marks = exam.mark(sheet, exam.load_key("first", ROOT / exam.EXAMS["first"][1]))
    said = {claim["claim"]: claim["finding"]["said"] for claim in sheet["claims"]}
    right = {exam.TRUE: "supported", exam.FALSE: "contradicted"}
    missed = [entry for entry in marks if entry["mark"] == exam.MISSED]
    assert len(missed) == 3
    assert all(
        said[claim] == right[entry["truth"]] for entry in missed for claim in entry["listed"]
    )
    truths = [entry["truth"] for entry in marks]
    assert [truths.count(truth) for truth in (exam.TRUE, exam.FALSE, exam.OPEN)] == [5, 5, 2]
    assert (exam.MOST_TRUE_MISSED, exam.MOST_FALSE_MISSED) == (1, 1)
    trial = clerk_file("clerk-trial")["claims"]
    assert [claim["finding"]["said"] for claim in trial] == ["supported", "contradicted"]
    assert [claim["finding"]["verdict"] for claim in trial] == ["supported", "unsettled"]
    words = flat_readme()
    assert (
        "In the first trial it ruled rightly on both claims, but on one it cited nothing" in words
    )
    assert (
        "To pass, the clerk had to file at least 4 of the 5 true claims and 4 of the 5 false ones "
        "rightly, and make no error that would mislead a reader."
    ) in words
    assert "the clerk had ruled rightly on the three claims it missed" in words
    assert "five true, five false and two that no source could settle (the open ones)" in words


def test_the_readme_and_the_help_point_to_an_exam_that_can_be_marked(capsys):
    # The clerk's file on each exam is kept, so sitting one again by the same model is refused.
    marked = "findings/clerk-exam-2.claude-haiku-5-5.json"
    assert (ROOT / marked).exists()
    assert f"uv run cbc exam {marked}" in flat_readme()
    with pytest.raises(SystemExit):
        cli.main(["exam", "--help"])
    printed = " ".join(capsys.readouterr().out.split())
    assert marked in printed.replace("- ", "-")
    assert "Hold it first" not in printed
    assert (
        "A findings file is never replaced, so on the first two sittings the command stops and "
        "says so."
    ) in flat_readme()


def test_ruff_leaves_the_notes_in_findings_alone():
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "findings" in settings["tool"]["ruff"]["extend-exclude"]


def test_the_readme_tells_of_the_hosted_sittings_that_were_held():
    records = {path.name: load(path) for path in committed_records()}
    judged = {ruling.load(path)["record"]["file"] for path in (ROOT / "rulings").glob("*.json")}
    left = [name for name in records if name not in {Path(file).name for file in judged}]
    assert left and all(name.startswith("hosted-") for name in left)
    readme = flat_readme()
    assert "Every sitting in `sittings/` but the hosted ones is already judged" in readme

    trial = records["hosted-trial-haiku-5-5.json"]
    made = sum(speech["state"] == "delivered" for speech in trial["speeches"])
    pins = count_checks(trial)
    cents = trial["hosted"]["cost_cents"]
    assert (made, pins["relocated"], pins["unresolved"]) == (9, 0, 0)
    told = f"In the first they wrote {pins['exact']} pointers in brackets, all of them exact,"
    assert f"{told} for {cents} cents." in readme
    texts = ["".join(part["text"] for part in speech["segments"]) for speech in trial["speeches"]]
    assert sum(map(pointers.numbers_left, texts)) == 3
    assert "Three more numbers like a pointer's stood outside any brackets" in readme
    assert f"twice debated *{trial['motion']}*" in readme

    again = records["hosted-trial-2-haiku-5-5.json"]
    texts = ["".join(part["text"] for part in speech["segments"]) for speech in again["speeches"]]
    assert sum(speech["state"] == "delivered" for speech in again["speeches"]) == 9
    assert "Both times they made all nine speeches." in readme
    pins = count_checks(again)
    assert (again["motion"], pins["relocated"], pins["unresolved"]) == (trial["motion"], 0, 0)
    told = (
        f"they wrote {pins['exact']}, all of them exact, for {again['hosted']['cost_cents']} cents"
    )
    first, second = (
        sum(
            pointers.at_another_speaker(mark, one, n)
            for n, made in enumerate(one["hosted"]["marks"], start=1)
            for mark in made
        )
        for one in (trial, again)
    )
    assert (
        f"Of those, {second} pointed at another speaker's words, as all {first} of the first "
        "trial did."
    ) in readme and first == count_checks(trial)["exact"]
    assert sum(map(pointers.numbers_left, texts)) == 0
    assert f"{told}, and no number was left unchecked." in readme

    trials = [
        one for one in records.values() if one.get("hosted") and one["motion"] == trial["motion"]
    ]
    assert len(trials) == 2 and all(one["started"].startswith("2027-01-01") for one in trials)
    assert "So far I have held two trials on the real service" in readme
    assert "On January 1, 2027, three speakers" in readme
    assert "The hosted chamber has held two trials" in readme
    assert sum(len(one["speeches"]) for one in trials) == 18 and "Eighteen speeches show" in readme


def test_the_check_notices_a_pointer_broken_on_purpose_as_often_as_the_readme_says():
    """Every sentence spoken on the local road is pointed at rightly, and then wrongly in three
    ways, by a speech that would come after the last."""
    exact, every, openings = Counter(), 0, 0
    sittings = [one for one in map(load, committed_records()) if one["started"] < "2027"]
    for record in sittings:
        papers = {
            speech["n"]: paper_sentences(record, speech["n"]) for speech in record["speeches"]
        }
        last = len(papers) + 1
        for paper, sentences in papers.items():
            beside = paper + 1 if paper + 1 in papers else paper - 1
            for n, sentence in enumerate(sentences, start=1):
                words = sentence.split()[:5]
                other = n + 1 if n < len(sentences) else n - 1
                pointed = {
                    "right": (paper, n, words),
                    "word": (paper, n, [*words[:-1], "zebra"]),
                    "sentence": (paper, other, words),
                    "speech": (beside, n, words),
                }
                every += 1
                for kind, (at, number, said) in pointed.items():
                    mark = f'{at}.{number} "{" ".join(said)}"'
                    held = pointers.pin_for(mark, record, last)["check"] == "exact"
                    exact[kind] += held
                    openings += held and kind == "speech" and n == 1
    readme = flat_readme()
    assert exact["right"] == every
    assert f"For each of the {every:,} sentences spoken in those {len(sittings)} sittings" in readme
    wrong = [exact[kind] for kind in ("word", "sentence", "speech")]
    assert "Of the wrong ones, {}, {} and {} passed as exact too.".format(*wrong) in readme
    assert f"Of the {wrong[2]}, {openings} are the first words of a speech" in readme
    assert f"about once in {round(every / wrong[2])}" in readme


def test_every_command_of_the_hosted_part_is_one_the_program_takes():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    part = readme.split("## 🛰️ A hosted sitting")[1].split("\n## ")[0]
    commands = re.findall(r"```bash\nuv run cbc (.+)\n```", part)
    assert len(commands) == 4
    for command in commands:
        cli.build_parser().parse_args(shlex.split(command.replace("<the file>", "a")))
    assert f"{hosted.DEFAULT_CAP} cents, unless you set another with `--max-cost`" in part
