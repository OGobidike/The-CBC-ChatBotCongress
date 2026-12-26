"""What may be committed under rulings/: every JSON file there is a live ruling file that holds
against the record it names, directly in rulings/, where `cbc tally rulings/*.json` finds it.
Every ruling file made on a live record is kept, so one that is unfinished, as one stopped at
the cost limit is, is allowed: the tally lists its sitting apart. A file of another kind, such
as the reader's own pick or notes in Markdown, is left alone. Were no ruling committed,
these would pass with nothing to check."""

import ast
import fnmatch
import io
import json
import re
import shutil
from pathlib import Path

import dotenv
import pytest
from judge_standin import JudgeServer, failure, label_biased
from standin import StandInServer, load_script
from test_judge import FIRST_SITTINGS

from cbc import cli, judge, ruling
from cbc.chamber import run_sitting
from cbc.cli import main
from cbc.record import new_record, save
from cbc.seats import load_personas

ROOT = Path(__file__).resolve().parent.parent
RULINGS = ROOT / "rulings"


def ruling_files(folder):
    """Every JSON file under a folder, read, or None for one that is not a ruling file."""
    found = []
    # Only *.json files are read. Any other file is ignored, on purpose: the reader's own pick,
    # written before judging in rulings/<record name>.pick.md, and their notes on where they
    # disagree with the judge, in rulings/<record name>.read.md, live here too, and nothing is
    # asserted about them.
    for path in sorted(folder.rglob("*.json")):
        try:
            text = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            text = None
        is_ruling = isinstance(text, dict) and text.get("format") == ruling.FORMAT
        found.append((path, text if is_ruling else None))
    return found


def problems(folder, root):
    """Why each ruling file under a folder could not be committed, by its path. Being
    unfinished is not among the reasons: every live ruling file is kept."""
    found = {}
    for path, sheet in ruling_files(folder):
        if sheet is None:
            found[path] = ["it is not a ruling file"]
            continue
        why = []
        if path.parent != folder:
            why.append("it is in a folder under rulings/, where the tally does not find it")
        if sheet.get("provenance") != "live":
            why.append("it was not made by a live judge")
        named = (sheet.get("record") or {}).get("file")
        record = root / named if isinstance(named, str) and named else None
        if record is None or not record.is_file():
            why.append("the record it names is not in the repository")
        else:
            why += ruling.faults(sheet, record.read_bytes())
        if why:
            found[path] = why
    return found


def test_every_ruling_committed_is_live_and_holds():
    if not RULINGS.exists():
        return
    assert problems(RULINGS, ROOT) == {}


def header_of(record_path, held=2):
    """A live ruling file on a record, begun as cbc judge begins one, through
    ruling.new_ruling_file and the keys judge.keys gives, with no request sent and no ruling
    made. A ruling file holds at least one ruling, and cbc judge never writes one that holds
    none (a test below shows it), so it holds one stand-in ruling for each of the first `held`
    keys, declined and with no tokens spent: enough for the check to rebuild every key and
    every count of hidden names. The counts are worked out here, name by name, not by the
    transcript the check builds."""
    data = record_path.read_bytes()
    record = json.loads(data)
    settings = {
        "model": judge.DEFAULT_JUDGE,
        "effort": judge.DEFAULT_JUDGE_EFFORT,
        "max_tokens": judge.DEFAULT_JUDGE_MAX_TOKENS,
        "fallbacks": False,
        "let_a_speaker_judge": False,
    }
    sheet = ruling.new_ruling_file(
        record=record,
        record_name=f"sittings/{record_path.name}",
        record_bytes=data,
        settings=settings,
        seed=judge.seed_of(data),
        seed_source="record",
        provenance="live",
        judged="2026-12-23T09:00:00Z",
        rubric=judge.rubric_text(),
    )
    for key in judge.keys(sheet["seed"], judge.seat_names(record))[:held]:
        spoken = [
            judge.speech_text(speech).strip()
            for speech in record["speeches"]
            if speech["state"] == "delivered"
        ]
        hidden = sum(judge.hide_names(text, key)[1] for text in [record["motion"], *spoken])
        asked = {
            "model": settings["model"],
            "stop_reason": "refusal",
            "max_tokens": settings["max_tokens"],
            "usage": {"input_tokens": 0, "output_tokens": 0},
        }
        sheet["rulings"].append(
            {
                "key": key,
                "names_hidden": hidden,
                "state": "declined",
                "answer": None,
                "asked": [asked],
            }
        )
    return sheet


def test_a_ruling_begun_on_each_real_record_and_committed_passes_the_check(tmp_path):
    # The step after the pick: a live ruling file on each real record, kept in rulings/ under
    # the name cbc judge gives it. The check rebuilds its keys and hidden-name counts from the
    # record, which is reading the sitting, not judging it.
    real = [ROOT / "sittings" / name for name in FIRST_SITTINGS]
    (tmp_path / "sittings").mkdir()
    (tmp_path / "rulings").mkdir()
    for path in real:
        shutil.copy(path, tmp_path / "sittings" / path.name)
        sheet = header_of(tmp_path / "sittings" / path.name)
        name = cli.ruling_path(f"sittings/{path.name}", judge.DEFAULT_JUDGE).name
        ruling.save(sheet, tmp_path / "rulings" / name)
        assert ruling.is_unfinished(sheet)
    assert len(list((tmp_path / "rulings").glob("*.json"))) == 2
    assert problems(tmp_path / "rulings", tmp_path) == {}


def test_the_check_finds_every_json_file_that_is_not_a_live_ruling_that_holds(tmp_path):
    record = tmp_path / "sittings" / "s.json"
    record.parent.mkdir()
    record.write_bytes(b'{"format": "cbc-record/1"}\n')
    good = {
        "format": ruling.FORMAT,
        "provenance": "live",
        "record": {"file": "sittings/s.json"},
        "rulings": [{}, {}, {}],
    }
    folder = tmp_path / "rulings"
    folder.mkdir()
    (folder / "pick.json").write_text('{"my pick": "Cicero"}\n', encoding="utf-8")
    (folder / "half.json").write_text('{"format": "cbc-rul', encoding="utf-8")
    (folder / "notes.md").write_text("Cicero, for the reasons below.\n", encoding="utf-8")
    (folder / "s.read.md").write_text("I disagree on clash.\n", encoding="utf-8")
    (folder / "stand-in.json").write_text(json.dumps(good | {"provenance": "stand-in"}))
    (folder / "moved.json").write_text(json.dumps(good | {"record": {"file": "gone.json"}}))
    (folder / "sub").mkdir()
    (folder / "sub" / "deeper.json").write_text(json.dumps(good))
    found = problems(folder, tmp_path)
    assert found[folder / "pick.json"] == ["it is not a ruling file"]
    assert found[folder / "half.json"] == ["it is not a ruling file"]
    assert folder / "notes.md" not in found  # not JSON: left alone
    assert folder / "s.read.md" not in found
    assert "it was not made by a live judge" in found[folder / "stand-in.json"]
    assert "the record it names is not in the repository" in found[folder / "moved.json"]
    assert (
        "it is in a folder under rulings/, where the tally does not find it"
        in found[folder / "sub" / "deeper.json"]
    )
    # Each of these also fails its own check against the record's bytes.
    assert len(found[folder / "stand-in.json"]) > 1


def test_a_live_finished_ruling_that_holds_passes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    motion, speeches = load_script()
    personas = load_personas()
    record = new_record(
        motion,
        personas,
        provenance="stand-in",
        started="2026-11-18T19:00:00Z",
        model="claude-fable-5-2",
        effort="medium",
        max_tokens=8_000,
        chair="system",
        fallbacks=True,
    )
    path = tmp_path / "sittings" / "s.json"
    run_sitting(
        StandInServer(speeches).client(),
        record,
        path,
        personas,
        io.StringIO(),
        provenance="stand-in",
    )
    client = JudgeServer(then=label_biased).client()
    code = main(
        ["judge", "sittings/s.json", "--out", "rulings/s.json"], client=client, out=io.StringIO()
    )
    assert code == 0
    assert (
        "it was not made by a live judge"
        in problems(tmp_path / "rulings", tmp_path)[tmp_path / "rulings" / "s.json"]
    )
    sheet = ruling.load(tmp_path / "rulings" / "s.json")
    ruling.save(sheet | {"provenance": "live"}, tmp_path / "rulings" / "s.json")
    assert problems(tmp_path / "rulings", tmp_path) == {}


def test_no_test_reads_the_developers_env_file():
    assert cli.load_dotenv is not dotenv.load_dotenv


def a_live_sitting(tmp_path, monkeypatch, clients=2):
    """A stand-in sitting on the docket's first motion, marked as a live one, in
    sittings/s.json, and the stand-in judge that `clients` runs of cbc judge will be handed
    when cbc makes its own client, for the real API, as my own runs do."""
    a_live_record(tmp_path, monkeypatch)
    made = JudgeServer(then=label_biased, model="claude-opus-5-6")
    handed = [made.client() for _ in range(clients)]  # one for each run, made beforehand
    monkeypatch.setattr("cbc.cli.anthropic.Anthropic", lambda *args, **kwargs: handed.pop(0))
    return made


def a_live_record(tmp_path, monkeypatch):
    """A stand-in sitting on the docket's first motion, marked as a live one, in
    sittings/s.json of the folder the test runs from, with the docket beside it. Its words
    are the stand-in's script: no sitting was held."""
    monkeypatch.chdir(tmp_path)
    motion, speeches = load_script()
    personas = load_personas()
    record = new_record(
        motion,
        personas,
        provenance="stand-in",
        started="2026-11-18T19:00:00Z",
        model="claude-fable-5-2",
        effort="medium",
        max_tokens=8_000,
        chair="system",
        fallbacks=True,
    )
    path = tmp_path / "sittings" / "s.json"
    run_sitting(
        StandInServer(speeches).client(),
        record,
        path,
        personas,
        io.StringIO(),
        provenance="stand-in",
    )
    # Argued on the docket's first motion, and marked as a live sitting.
    docket = ROOT / "docket" / "motions.md"
    held = json.loads(path.read_bytes())
    held["motion"] = ruling.docket_motions(docket.read_text(encoding="utf-8"))[0]
    held["motion_sentences"] = [held["motion"]]
    held["provenance"] = "live"
    for speech in held["speeches"]:
        for segment in speech["segments"]:
            segment["pins"] = []
    save(held, path)
    (tmp_path / "docket").mkdir()
    shutil.copy(docket, tmp_path / "docket" / "motions.md")
    return path


def test_a_live_judging_stopped_and_carried_on_holds_and_is_counted(tmp_path, monkeypatch):
    """The path I run first: no client handed in, so cbc makes its own, for the real
    API. Here that client is the stand-in's, replying as the judge asked for."""
    made = a_live_sitting(tmp_path, monkeypatch)
    args = ["judge", "sittings/s.json", "--out", "rulings/s.json"]
    assert main([*args, "--max-cost", "0.03"], out=io.StringIO()) == 0
    partial = ruling.load(tmp_path / "rulings" / "s.json")
    assert partial["provenance"] == "live"
    assert len(partial["rulings"]) == 1
    assert main(["judge", "--resume", "rulings/s.json"], out=io.StringIO()) == 0
    assert len(made.requests) == 3
    assert problems(tmp_path / "rulings", tmp_path) == {}
    printed = io.StringIO()
    assert main(["tally", "rulings/s.json"], out=printed) == 0
    assert printed.getvalue().startswith(
        "Counted: 1 sitting, judged by claude-opus-5-6 at effort high.\n"
    )
    assert "stand-in" not in printed.getvalue()


def test_a_finished_file_and_an_unfinished_one_pass_and_a_file_that_does_not_hold_fails(
    tmp_path, monkeypatch
):
    a_live_sitting(tmp_path, monkeypatch, clients=2)
    judging = ["judge", "sittings/s.json", "--out"]
    assert main([*judging, "rulings/whole.json"], out=io.StringIO()) == 0
    # The same sitting is judged once by each judge: the unfinished one at another effort.
    stopped = [*judging, "rulings/stopped.json", "--max-cost", "0.03", "--effort", "medium"]
    assert main(stopped, out=io.StringIO()) == 0
    assert len(ruling.load(tmp_path / "rulings" / "stopped.json")["rulings"]) == 1
    (tmp_path / "rulings" / "s.pick.md").write_text("Cicero.\n", encoding="utf-8")
    (tmp_path / "rulings" / "s.read.md").write_text("I disagree on clash.\n", encoding="utf-8")
    assert problems(tmp_path / "rulings", tmp_path) == {}
    # A file that does not hold still fails.
    broken = ruling.load(tmp_path / "rulings" / "whole.json")
    broken["rulings"][1]["key"] = dict(broken["rulings"][0]["key"])
    ruling.save(broken, tmp_path / "rulings" / "broken.json")
    found = problems(tmp_path / "rulings", tmp_path)
    assert list(found) == [tmp_path / "rulings" / "broken.json"]
    assert (
        "a speaker has the same seat under the first and second keys"
        in found[tmp_path / "rulings" / "broken.json"]
    )


def test_what_a_killed_judging_leaves_in_rulings_is_ignored_by_git():
    # A save killed between its draft and the move, or a run killed while it checks the
    # folder can be written, leaves a file of its own in rulings/. Everything else in rulings/
    # is committed, so git must ignore these.
    patterns = [
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    for left in (f"{ruling.DRAFT_PREFIX}k09fs_zu{ruling.DRAFT_SUFFIX}", ".cbc-8hf7vklp.probe"):
        assert any(fnmatch.fnmatchcase(left, pattern) for pattern in patterns), left
    for kept in ("s.claude-opus-5-6.json", "s.pick.md", "s.read.md"):
        assert not any(fnmatch.fnmatchcase(kept, pattern) for pattern in patterns), kept


def test_a_live_judging_is_saved_only_in_rulings(tmp_path, monkeypatch):
    # Every ruling file on a live record is kept in rulings/, where the tally reads them all,
    # and none is moved there but a rescue: a file saved elsewhere could never be counted.
    # The tally reads rulings/*.json, which passes over a name that does not end in .json or
    # begins with a dot, and so does the check for a sitting already judged.
    made = a_live_sitting(tmp_path, monkeypatch, clients=1)
    for elsewhere in (
        "trial.json",
        "rulings/trials/t.json",
        "sittings/t.json",
        "rulings/rules-game.high",
        "rulings/s.json.bak",
        "rulings/.q.json",
        "rulings/.json",
    ):
        printed = io.StringIO()
        assert main(["judge", "sittings/s.json", "--out", elsewhere], out=printed) == 2
        assert " ".join(printed.getvalue().split()) == (
            "A ruling file on a live record is kept in rulings/, where cbc tally rulings/*.json "
            "reads every one, so --out must name a .json file directly in rulings/, with a name "
            "that does not begin with a dot. Leave --out out to save it there under its default "
            "name."
        )
        assert not (tmp_path / elsewhere).exists()
    assert made.requests == []
    assert (
        main(["judge", "sittings/s.json", "--out", "./rulings/named.json"], out=io.StringIO()) == 0
    )
    assert len(ruling.load(tmp_path / "rulings" / "named.json")["rulings"]) == 3


# The calls that list a folder: a path's own (ROOT.glob, path.iterdir), a module's (os.listdir,
# glob.glob, os.walk), or one imported by name (from os import listdir, from glob import glob).
# And text that names files in sittings/ by a wildcard.
LISTS_A_FOLDER = {"glob", "rglob", "iglob", "iterdir", "listdir", "scandir", "walk"}
LISTS_BY_NAME = {"glob", "iglob", "listdir", "scandir"}
SITTINGS_BY_WILDCARD = re.compile(r"(^|[/\\])sittings[/\\][^/\\]*[*?[]")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _names_sittings(value):
    return isinstance(value, str) and "sittings" in re.split(r"[/\\]", value)


def _own_nodes(scope):
    """The nodes of a module or function, leaving out the functions defined inside it."""
    waiting = list(ast.iter_child_nodes(scope))
    while waiting:
        node = waiting.pop()
        yield node
        if not isinstance(node, FUNCTIONS):
            waiting.extend(ast.iter_child_nodes(node))


def _bindings(node):
    """Each target a node binds, with the value it is bound to."""
    if isinstance(node, ast.Assign):
        return [(target, node.value) for target in node.targets]
    if isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
        return [(node.target, node.value)]
    if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
        return [(node.target, node.iter)]
    if isinstance(node, ast.withitem) and node.optional_vars is not None:
        return [(node.optional_vars, node.context_expr)]
    return []


def _parameters(function):
    """Each parameter of a function that has a default, with its default."""
    given = [*function.args.posonlyargs, *function.args.args]
    pairs = list(zip(given[len(given) - len(function.args.defaults) :], function.args.defaults))
    pairs += [
        (arg, value)
        for arg, value in zip(function.args.kwonlyargs, function.args.kw_defaults)
        if value is not None
    ]
    return [(ast.Name(id=arg.arg), value) for arg, value in pairs]


def _from_conftest(tree, shared):
    """The names a module imports from conftest that conftest binds to sittings/ (`shared`),
    as the module calls them, and the names it gives conftest itself."""
    names, modules = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "conftest":
            names |= {alias.asname or alias.name for alias in node.names if alias.name in shared}
        elif isinstance(node, ast.Import):
            modules |= {
                alias.asname or alias.name for alias in node.names if alias.name == "conftest"
            }
    return names, modules


def names_bound_to_sittings(source):
    """The names a module binds to sittings/ at its top."""
    return lines_that_list_sittings(source, shared=set(), bound_at_top=True)


def lines_that_list_sittings(source, shared=None, *, bound_at_top=False):
    """The lines of a module's source that list sittings/: a call that lists a folder (a
    path's glob, rglob or iterdir, os.listdir, os.scandir, os.walk, glob.glob, or glob
    imported by name) on a path or with an argument that names sittings, directly or through
    a name bound to one in the same function or at the top of the module, or imported from
    conftest, which binds names to sittings/ (`shared`, read from conftest when not given);
    and any text that names files in sittings/ by a wildcard, such as "sittings/*.json"."""
    tree = ast.parse(source)
    found = set()
    if shared is None:
        shared = names_bound_to_sittings((ROOT / "tests" / "conftest.py").read_text("utf-8"))
    imported, modules = _from_conftest(tree, shared)

    def names_sittings(node, bound):
        return any(
            (isinstance(inner, ast.Constant) and _names_sittings(inner.value))
            or (isinstance(inner, ast.Name) and inner.id in bound)
            or (
                isinstance(inner, ast.Attribute)
                and isinstance(inner.value, ast.Name)
                and inner.value.id in modules
                and inner.attr in shared
            )
            for inner in ast.walk(node)
        )

    def scan(scope, outer):
        nodes = list(_own_nodes(scope))
        pairs = [pair for node in nodes for pair in _bindings(node)]
        if isinstance(scope, FUNCTIONS):
            pairs += _parameters(scope)
        bound = set(outer)
        grew = True
        while grew:  # a name bound to a name bound to sittings/ names it too
            grew = False
            for target, value in pairs:
                if names_sittings(value, bound):
                    for name in ast.walk(target):
                        if isinstance(name, ast.Name) and name.id not in bound:
                            bound.add(name.id)
                            grew = True
        for node in nodes:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if SITTINGS_BY_WILDCARD.search(node.value):
                    found.add(node.lineno)
            elif isinstance(node, ast.Call):
                function = node.func
                if isinstance(function, ast.Attribute):
                    lists = function.attr in LISTS_A_FOLDER
                    given = [function.value]
                else:
                    lists = isinstance(function, ast.Name) and function.id in LISTS_BY_NAME
                    given = []
                given += [*node.args, *(keyword.value for keyword in node.keywords)]
                if lists and any(names_sittings(part, bound) for part in given):
                    found.add(node.lineno)
            elif isinstance(node, FUNCTIONS):
                scan(node, bound)
        return bound

    at_top = scan(tree, imported)
    return at_top if bound_at_top else sorted(found)


def test_tests_that_read_the_first_sittings_name_them_so_a_new_sitting_can_be_committed():
    # A third sitting committed to sittings/ with its ruling, as the README asks, must not
    # turn the suite red. So a test about the first two sittings names them, and checks that
    # hold for any sitting read every record through conftest, the one module that lists
    # sittings/.
    looked_at = []
    for path in sorted((ROOT / "tests").glob("*.py")):
        if path.name == "conftest.py":
            continue
        looked_at.append(path.name)
        assert lines_that_list_sittings(path.read_text(encoding="utf-8")) == [], path.name
    assert {"test_judge.py", "test_tally.py", "test_sittings_folder.py"} <= set(looked_at)
    assert lines_that_list_sittings((ROOT / "tests" / "conftest.py").read_text("utf-8"))


@pytest.mark.parametrize(
    "listing",
    [
        'sorted((ROOT / "sittings").glob("*.json"))',
        'list((ROOT / "sittings").rglob("*.json"))',
        'SITTINGS = ROOT / "sittings"\nfor path in SITTINGS.iterdir():\n    pass',
        'FOLDER = ROOT / "sittings"\nHERE = FOLDER\nnames = sorted(HERE.iterdir())',
        'names = os.listdir(ROOT / "sittings")',
        'names = os.listdir("sittings")',
        'with os.scandir(str(ROOT) + "/sittings") as found:\n    pass',
        'for top, folders, files in os.walk(ROOT / "sittings"):\n    pass',
        'names = glob.glob("sittings/*.json")',
        'names = sorted(ROOT.glob("sittings/*.json"))',
        'def records(folder=ROOT / "sittings"):\n    return list(folder.glob("*.json"))',
        'from conftest import SITTINGS\nfor path in sorted(SITTINGS.glob("*.json")):\n    pass',
        'from conftest import SITTINGS as FOLDER\nnames = list(FOLDER.rglob("*.json"))',
        "import conftest\nnames = list(conftest.SITTINGS.iterdir())",
        "import conftest as shared\nnames = os.listdir(shared.SITTINGS)",
        'from glob import glob\nnames = glob(str(ROOT / "sittings") + "/*.json")',
        'from glob import glob\nnames = glob(os.path.join(ROOT, "sittings", "*.json"))',
    ],
)
def test_the_scan_finds_sittings_listed_by_each_route(listing):
    assert lines_that_list_sittings(listing)


def test_conftest_binds_sittings_to_the_name_the_scan_looks_for():
    conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "SITTINGS" in names_bound_to_sittings(conftest)


def test_the_scan_leaves_alone_what_lists_no_sittings():
    for source in (
        'from conftest import MOTION\nnames = sorted(Path("rulings").glob("*.json"))',
        'import conftest\nnames = list(conftest.ROOT.glob("src/*.py"))',
        'from glob import glob\nnames = glob("rulings/*.json")',
        'record = tmp_path / "sittings" / "s.json"\nrecord.read_bytes()',
        'names = sorted(Path("rulings").glob("*.json"))',
        'main(["judge", "sittings/s.json", "--out", "rulings/s.json"])',
        'texts = sorted(ROOT.glob("src/cbc/*.py"))',
    ):
        assert lines_that_list_sittings(source) == [], source


def test_cbc_judge_never_writes_a_ruling_file_that_holds_no_ruling(tmp_path, monkeypatch):
    # A judging that ends before its first ruling is saved writes no file: stopped by the
    # cost limit before any request, or by an error on the first request.
    made = a_live_sitting(tmp_path, monkeypatch, clients=2)
    args = ["judge", "sittings/s.json", "--out", "rulings/s.json"]
    assert main([*args, "--max-cost", "0"], out=io.StringIO()) == 0
    assert made.requests == []
    made.script.append(failure(529))
    assert main(args, out=io.StringIO()) == 1
    assert len(made.requests) == 1
    assert not (tmp_path / "rulings").exists() or list((tmp_path / "rulings").iterdir()) == []
