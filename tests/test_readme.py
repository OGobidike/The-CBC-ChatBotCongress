"""The README shows a passage from a real sitting, and what the judge made of the first two.
These check each against the files it came from."""

import io
import re
import tomllib
from pathlib import Path

import pytest

from cbc import judge, pricing, printer, ruling
from cbc.record import load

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
