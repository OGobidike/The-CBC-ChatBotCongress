"""What may be committed under findings/: every JSON file there is a live findings file that
holds against the record it names, and that record is in the repository. An unfinished file is
allowed, because every file a live run made is kept. With none committed yet, these pass with
nothing to check."""

import shutil
import subprocess
from pathlib import Path

import pytest
from clerk_standin import CITIES, finds, listed
from test_clerk import BEST_OF_TIMES, FALSE_CITATION, FOUND, RECORD, cbc, chamber  # noqa: F401

from cbc import findings
from cbc.record import load

ROOT = Path(__file__).resolve().parent.parent


def problems(root):
    """Why each file in a repository's findings/ could not be committed, by its path."""
    found = {}
    for path in sorted((root / "findings").rglob("*.json")):
        why = problem(path, root)
        if why:
            found[path.relative_to(root).as_posix()] = why
    return found


def problem(path, root):
    try:
        sheet = findings.load(path)
        if sheet["provenance"] != "live":
            return "it is not marked as a live run"
        record = root / sheet["record"]["file"]
        faults = findings.faults(sheet, load(record), record.read_bytes())
    except (OSError, ValueError, KeyError, TypeError) as error:
        return f"it or its record could not be read ({type(error).__name__})"
    return "; ".join(faults)


def test_every_findings_file_committed_here_holds():
    assert problems(ROOT) == {}


@pytest.fixture
def committed(chamber):  # noqa: F811
    """A findings file as a live run leaves it, in a repository of its own."""
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    assert cbc("clerk", RECORD)[0] == 0
    return findings.load(FOUND)


def test_a_live_file_whose_record_is_there_may_be_committed(committed):
    # The real client was built, as it is for a real run, so the file is marked as live.
    assert problems(Path.cwd()) == {}
    # The copies of the pages stay behind, and the file holds without them.
    for page in Path("findings/pages").glob("*.txt"):
        page.unlink()
    assert problems(Path.cwd()) == {}


def test_what_may_not_be_committed(committed):
    findings.save(committed | {"provenance": "stand-in"}, "findings/a.json")
    committed["claims"][0]["finding"]["verdict"] = "supported"
    findings.save(committed, "findings/deeper/b.json")
    Path("findings/c.json").write_text("[]", encoding="utf-8")
    Path(RECORD).rename("sittings/moved.json")
    found = problems(Path.cwd())
    assert sorted(found) == [
        "findings/a.json", "findings/c.json", "findings/deeper/b.json", FOUND,
    ]  # fmt: skip
    assert "not marked as a live run" in found["findings/a.json"]
    Path("sittings/moved.json").rename(RECORD)
    assert "filed as supported" in problems(Path.cwd())["findings/deeper/b.json"]


@pytest.mark.parametrize("out", ["x.json", "runs/x.json", "findings/trial/x.json"])
def test_git_leaves_the_text_of_the_pages_alone(chamber, out):  # noqa: F811
    chamber(listed(FALSE_CITATION), finds(CITIES, BEST_OF_TIMES, "CONTRADICTED"))
    assert cbc("clerk", RECORD, "--out", out)[0] == 0
    assert list(Path(out).with_name("pages").glob("*.txt"))
    subprocess.run(["git", "init", "-q"], check=True)
    listing = ["git", "status", "--porcelain", "--untracked-files=all"]
    status = subprocess.run(listing, check=True, capture_output=True, text=True).stdout
    assert sorted(status.splitlines()) == sorted([f"?? {RECORD}", f"?? {out}"])


def test_git_never_leaves_a_findings_file_out_of_a_commit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    shutil.copy(ROOT / ".gitignore", tmp_path)
    subprocess.run(["git", "init", "-q"], check=True)
    names = ["findings/s.claude-haiku-5-5.json", "s.claude-haiku-5-5.json"]
    asked = subprocess.run(
        ["git", "check-ignore", *names, "x.json.tmp"], check=False, capture_output=True, text=True
    )
    assert asked.stdout.split() == ["x.json.tmp"]
