"""The README shows a passage from a real sitting. This checks it against the record."""

import io
import re
import tomllib
from pathlib import Path

import pytest

from cbc import printer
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
