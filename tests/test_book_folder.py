"""What may be committed under book/: a Book of live rulings that `cbc book check` finds
nothing wrong with, run on a copy of the repository's own book/, rulings/, sittings/ and
docs/. With no Book committed yet, this passes with nothing to check."""

import shutil
from pathlib import Path

import pytest
from book_standin import FIRST, cbc, flat, held_and_judged

from cbc import precedent

ROOT = Path(__file__).resolve().parent.parent


def problems(root, tmp_path, monkeypatch):
    """What is wrong with the Book in a repository, in the words of `cbc book check`."""
    if not (root / "book").exists():
        return []
    there = tmp_path / "copy"
    there.mkdir()
    for folder in ("book", "rulings", "sittings", "docs"):
        if (root / folder).exists():
            shutil.copytree(root / folder, there / folder)
    monkeypatch.chdir(there)
    code, printed = cbc("book", "check")
    found = [] if code == 0 else [flat(printed)]
    if "was not built again" in flat(printed):
        found.append("a case's ruling file or record is not in the repository")
    strays = [path.name for path in sorted(Path("book").iterdir()) if path.suffix != ".json"]
    if strays:
        found.append(f"book/ holds something that is no case: {', '.join(strays)}")
    if code == 0:
        kinds = {precedent.entry_of(case)["provenance"] for _, case in precedent.load("book")}
        if kinds - {"live"}:
            found.append("it holds rulings that no live judge made")
    return found


def test_the_book_committed_here_holds(tmp_path, monkeypatch):
    assert problems(ROOT, tmp_path, monkeypatch) == []


@pytest.fixture
def repository(tmp_path, monkeypatch):
    """A repository with a Book of one case."""
    root = tmp_path / "repository"
    root.mkdir()
    monkeypatch.chdir(root)
    held_and_judged("one", FIRST, "Cicero")
    return root


def test_a_stand_ins_book_may_not_be_committed(repository, tmp_path, monkeypatch):
    assert problems(repository, tmp_path, monkeypatch) == [
        "it holds rulings that no live judge made"
    ]


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (lambda root: (root / "rulings/one.claude-opus-5-6.json").unlink(), "not in the repos"),
        (lambda root: (root / "sittings/one.json").unlink(), "not in the repository"),
        (lambda root: (root / "book/notes.md").write_text("x"), "no case: notes.md"),
        (lambda root: (root / "book/case-003.json").write_text("{}"), "case-003.json stands"),
        (lambda root: (root / "sittings/one.json").write_text("{}"), "does not hold"),
    ],
)
def test_a_book_that_is_not_whole_is_caught(repository, tmp_path, monkeypatch, spoil, said):
    spoil(repository)
    assert any(said in problem for problem in problems(repository, tmp_path, monkeypatch))


def test_the_repositorys_own_book_is_kept_out_of_every_other_test(monkeypatch):
    # A test that runs from the repository's folder must not be handed a real past ruling.
    monkeypatch.chdir(ROOT)
    assert precedent.load(precedent.FOLDER) == []
