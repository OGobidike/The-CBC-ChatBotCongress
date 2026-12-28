"""The clerk's commands: `cbc clerk`, `cbc findings` and `cbc exam`.

They are part of the command line in cli.py, which hands them on to here, and they use its
ways of reading a record, wrapping a message and naming a file.
"""

import argparse
import shlex
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

import anthropic
import httpx2

from cbc import chair, clerk, cli, exam, findings, judge, printer
from cbc.chamber import EFFORTS, ReplyLost
from cbc.pricing import SEARCH_PRICE, dollars, limit_to_finish

DEFAULT_MAX_COST = 1.00

CLERK_NO_KEY = cli.NO_KEY.replace("to hold a sitting", "to look claims up")
RESUME_KEEPS_ITS_SETTINGS = (
    "--resume carries on with the record and settings in the findings file. Leave out the "
    "record, --model, --effort and --out. Name the record with --record only if it is not "
    "found from here."
)
CUT_OFF = "A request cut off on the way is counted in no file, though it may have been charged."


@dataclass
class Lost:
    """What a run paid for and could not put in the findings file."""

    asked: list[dict[str, Any]] = field(default_factory=list)
    to_another_run: bool = False  # which had changed the file, so it was left as it is


class Changed(Exception):
    """The findings file is not as this run last read or saved it, or it is gone."""


def add_commands(commands: Any, help_format: Any) -> None:
    """Add the clerk's three commands to the parser."""
    look = commands.add_parser(
        "clerk",
        formatter_class=help_format,
        help="look up each claim of fact that a recorded sitting made",
        description=(
            "Look up each claim of fact in a finished sitting. The clerk lists the claims, "
            "searches the web for each, opens pages, and files it as supported, contradicted "
            "or unsettled. The findings file is saved after the list and after every claim. "
            f"{findings.WHAT_A_FINDING_SHOWS}"
        ),
    )
    look.add_argument("path", nargs="?", help="the record file of a finished sitting")
    look.add_argument(
        "--model", help=f"the Claude model that looks claims up (default: {clerk.DEFAULT_CLERK})"
    )
    look.add_argument(
        "--effort",
        choices=EFFORTS,
        help=f"how hard the clerk works on each claim (default: {clerk.DEFAULT_CLERK_EFFORT})",
    )
    look.add_argument(
        "--out",
        metavar="PATH",
        help="where the findings are saved (default: findings/<record name>.<model>.json)",
    )
    look.add_argument(
        "--resume",
        metavar="FINDINGS_FILE",
        help="carry on an unfinished findings file, with the record and settings in it",
    )
    look.add_argument(
        "--record",
        metavar="PATH",
        help="with --resume: the record, when the name the file keeps is not found from here",
    )
    look.add_argument(
        "--max-cost",
        type=float,
        default=DEFAULT_MAX_COST,
        metavar="D",
        help=(
            "stop before a claim once the estimated cost has reached this many dollars "
            "(default: %(default).2f)"
        ),
    )

    sheet = commands.add_parser(
        "findings",
        formatter_class=help_format,
        help="print and check what the clerk found",
        description=(
            "Print a findings file and check it: every claim against the record, every verdict "
            "against what the clerk said and cited, and every passage against its page, where "
            f"the page is still kept. No API key, no network. {findings.WHAT_A_FINDING_SHOWS}"
        ),
    )
    sheet.add_argument("path", help="the findings file")
    sheet.add_argument(
        "--reports", action="store_true", help="print the clerk's report on every claim"
    )
    sheet.add_argument(
        "--record", metavar="PATH", help="the record (default: the path the findings file names)"
    )

    marking = commands.add_parser(
        "exam",
        formatter_class=help_format,
        help="mark the clerk's findings on the exam sitting",
        description=(
            "Mark an exam the clerk has sat, by its findings file. One is kept in "
            "findings/clerk-exam-2.claude-haiku-5-5.json. An exam is a scripted sitting with "
            "twelve claims planted in it, five true, five false and two that no source can "
            "settle, and a key the clerk is never sent. There are two, and each findings file "
            "is marked by the key of the exam it was made from. No API key, no network."
        ),
    )
    marking.add_argument("path", help="the findings file made from the exam sitting")
    marking.add_argument(
        "--key", metavar="PATH", help="the answer key (default: the one kept beside that exam)"
    )
    marking.add_argument(
        "--record",
        metavar="PATH",
        help="the exam sitting (default: the path the findings file names)",
    )


def run(args: argparse.Namespace, client: Any, out: TextIO, now: datetime | None) -> int:
    if args.command == "clerk":
        return _clerk(args, client, out, now)
    if args.command == "findings":
        return _findings(args, out)
    return _exam(args, out)


# --- cbc clerk ------------------------------------------------------------------------------


def _clerk(args: argparse.Namespace, client: Any, out: TextIO, now: datetime | None) -> int:
    cli.load_dotenv()
    provenance = "live" if client is None else "stand-in"
    on_disk = None
    try:
        if args.resume is not None:
            sheet, path, record, on_disk = _to_resume(args, provenance)
        else:
            sheet, path, record = _fresh(args, provenance, now)
    except (OSError, ValueError) as error:
        print(cli._message(str(error)), file=out)
        return 2
    named = args.record or _named_from_here(args.path)
    lost = Lost()
    print(_what_it_costs(sheet["clerk"]["model"], args.max_cost), file=out)
    if client is None:
        client = anthropic.Anthropic()
    try:
        return _work(client, record, sheet, path, on_disk, named, args.max_cost, lost, out)
    except clerk.NoList as error:
        print("\n" + cli._fill(f"The claims could not be listed: {error}."), file=out)
        print(cli._message(_what_is_kept(sheet, path, named, lost)), file=out)
        return 1
    except Changed:
        if _is_gone(path):
            print("\n" + cli._message(_what_is_kept(sheet, path, named, lost)), file=out)
            return 1
        said = (
            f"Another run has changed {printer.path(path)}, so this one stopped and left it as "
            "it is."
        )
        if lost.asked:
            spent = dollars(findings.cost(sheet, lost.asked))
            said += f" What this run asked last cost about {spent} and is not kept there."
        print("\n" + cli._fill(said), file=out)
        return 1
    except TypeError as error:
        # The SDK raises this before any request when it finds no key at all.
        if "authentication" not in str(error):
            raise
        print(f"\n{CLERK_NO_KEY}", file=out)
        return 2
    except anthropic.AuthenticationError as error:
        print(cli._refused_key(error, CLERK_NO_KEY), file=out)
        print("\n" + cli._message(_what_is_kept(sheet, path, named, lost)), file=out)
        return 2
    except clerk.Garbled as error:
        print(f"\nA reply from Claude could not be read ({error}).", file=out)
    except (anthropic.APIConnectionError, httpx2.RequestError, ReplyLost):
        print("\nThe connection to Claude was lost before the reply was whole.", file=out)
    except anthropic.APIStatusError as error:
        print(
            "\n" + cli._fill(f"Claude replied with an error: {cli._api_message(error)}"), file=out
        )
    except KeyboardInterrupt:
        print("\nStopped.", file=out)
    except (OSError, UnicodeEncodeError) as error:
        where = printer.path(path)
        said = f"The findings could not be read or saved at {where}: {cli._why(error)}."
        print("\n" + cli._fill(said), file=out)
        print(cli._message(_what_is_kept(sheet, path, named, lost)), file=out)
        return 1
    print(cli._message(CUT_OFF + "\n" + _what_is_kept(sheet, path, named, lost)), file=out)
    return 1


def _work(
    client: Any,
    record: dict[str, Any],
    sheet: dict[str, Any],
    path: Path,
    on_disk: bytes | None,
    named: str | None,
    max_cost: float,
    lost: Lost,
    out: TextIO,
) -> int:
    """List the claims, unless the file holds them already, and look each one up in turn.
    `on_disk` is the file as it was read, when it was there already, and `named` is the record's
    path when a command has to name it.

    Whatever cuts this off, every reply that came back whole is counted: in the file when it
    can be, and in what the screen says was spent. Those of a lookup that could not be put in
    the file are kept in `lost`, as when another run has changed it: the file is then left as
    it is, and the screen says that they are not kept.
    """
    if on_disk is None:
        print("\nThe clerk is reading the sitting for claims of fact...", file=out)
        asked: list[dict[str, Any]] = []
        claims = None
        try:
            claims = clerk.list_claims(client, record, sheet["clerk"], asked)
            held = sheet | {"claims": claims, "listing": asked}
            # The first save replaces nothing: another run may have saved a file there meanwhile.
            findings.save(held, path, replace=False)
        except BaseException as error:
            sheet["cut_off"] += asked
            if asked and claims is None and not isinstance(error, clerk.NoList):
                print("\nThe first list it gave could not be used.", file=out)
            raise
        sheet.update(held)
        on_disk = findings.written(sheet)
    total, left = len(sheet["claims"]), findings.unfinished(sheet)
    of_them = f"{left} of {total} claims left" if left < total else printer.counted(total, "claim")
    print(f"\n  {of_them} to look up", file=out)
    for claim in sheet["claims"]:
        if claim["finding"] is not None:
            continue
        spent = findings.cost(sheet)
        if spent >= max_cost:
            said = (
                f"Stopped before claim {claim['n']}: the estimated cost has reached "
                f"{dollars(max_cost)} (--max-cost)."
            )
            print("\n" + cli._fill(said), file=out)
            limit = limit_to_finish(spent, max_cost or DEFAULT_MAX_COST)
            print(cli._message(_what_is_kept(sheet, path, named, lost, limit)), file=out)
            return 0
        _same(path, on_disk)
        line = findings.shown(claim["claim"], 200)
        print("\n" + printer.naming(f"[{claim['n']} of {total}] {line}", "", "  "), file=out)
        asked = []
        try:
            finding, pages = clerk.look_up(client, claim, sheet["clerk"], asked)
        except BaseException:
            sheet["cut_off"] += asked
            lost.asked += asked
            # What stopped the run is told first. That what was paid for is not kept, or that
            # another run has changed the file, is told after it.
            try:
                _same(path, on_disk)
                if asked:
                    findings.save(sheet, path)
                    lost.asked.clear()
            except Changed:
                lost.to_another_run = True
            except OSError:
                pass
            raise
        try:
            _same(path, on_disk)
            claim["finding"] = finding
            findings.save(sheet, path)
        except BaseException:
            claim["finding"] = None  # it was never saved, so it is not said to be kept
            sheet["cut_off"] += asked
            lost.asked += asked
            raise
        on_disk = findings.written(sheet)
        why = f": {finding['why']}" if finding["why"] else ""
        so_far = f"About {dollars(findings.cost(sheet))} so far."
        print(printer.naming(f"{finding['verdict']}{why}. {so_far}", "  "), file=out)
        folder = findings.pages_folder(path)
        try:
            findings.keep_pages(pages, folder)
        except OSError as error:
            said = (
                f"No copy of its pages could be kept in {printer.path(folder)}: "
                f"{cli._why(error)}. The finding is saved, but its passages cannot be checked "
                "again here."
            )
            print(cli._fill(said), file=out)
    print(file=out)
    findings.show(sheet, out)
    again = _command("findings", path, named)
    said = f"\nThe findings are in {printer.path(path)}.\nPrint them again with: {again}"
    print(cli._message(said), file=out)
    return 0


def _same(path: Path, on_disk: bytes) -> None:
    """Raise Changed unless the file is as this run last read or saved it. It is looked at
    before each lookup, so that nothing is paid for in vain, and again before each save."""
    if _is_gone(path) or path.read_bytes() != on_disk:
        raise Changed


def _is_gone(path: Path) -> bool:
    """Whether there is no file at `path`. One that is there and cannot be read is not gone."""
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _named_from_here(path: str | None) -> str | None:
    """The record's path to name in a command, when the name that the findings file keeps does
    not lead back to it from here, as for a record outside the current folder."""
    if path is None or Path(cli.record_name(path)).resolve() == Path(path).resolve():
        return None
    return path


def _command(name: str, path: str | Path, record: str | None) -> str:
    """A command to copy, for a findings file. A record that had to be named is named again."""
    named = f" --record {shlex.quote(record)}" if record else ""
    return f"cbc {name} {shlex.quote(str(path))}{named}"


def _what_it_costs(model: str, max_cost: float) -> str:
    """What a run can cost, in plain words, printed before the first request."""
    searches = clerk.SEARCHES * SEARCH_PRICE
    return cli._fill(
        f"Each claim may take up to {clerk.SEARCHES} web searches ({dollars(searches)}), plus "
        f"what {model} reads and writes. The clerk stops before a claim once its estimated "
        f"cost has reached {dollars(max_cost)} (--max-cost), so it can pass that by one claim. "
        "The list of claims comes first, and the limit does not hold it back."
    )


def _what_is_kept(
    sheet: dict[str, Any],
    path: Path,
    record: str | None,
    lost: Lost,
    limit: float | None = None,
) -> str:
    """What a run that stopped has kept, what it cost, and the command that carries it on."""
    spent = findings.cost(sheet)
    cost = f" The replies that came back whole cost about {dollars(spent)}." if spent else ""
    if not sheet["listing"]:
        return f"This run wrote no findings file.{cost}"
    if _is_gone(path):
        return f"There is no file at {printer.path(path)} any more.{cost}"
    if lost.asked:
        cost += " What was asked last was paid for and is not kept."
    done = len(sheet["claims"]) - findings.unfinished(sheet)
    command = _command("clerk --resume", path, record)
    label = "Carry on with:"
    if limit is not None:
        label, command = "Carry on with a higher limit:", f"{command} --max-cost {limit:.2f}"
    if lost.to_another_run:
        kept = f"Another run has changed {printer.path(path)}, so it was left as it is."
    else:
        claims = f"({done} of {len(sheet['claims'])} claims)"
        kept = f"The findings so far {claims} are kept in {printer.path(path)}."
    return f"{kept}{cost}\n{label} {command}"


def _fresh(
    args: argparse.Namespace, provenance: str, now: datetime | None
) -> tuple[dict[str, Any], Path, dict[str, Any]]:
    """A findings file with nothing in it yet, where it goes, and its record. Raises
    ValueError with plain words."""
    if args.path is None:
        raise ValueError("Name the record of a finished sitting: cbc clerk sittings/<name>.json")
    if args.record is not None:
        raise ValueError("--record goes with --resume. Name the record by itself instead.")
    cli._printable_path(args.path, "for the record", "Move or rename it first.")
    record = cli._load_checked(args.path)
    why = judge.unfinished(record, args.path)
    # The judge also refuses a whole sitting in which a speaker gave no speech. The clerk does
    # not: what the others said can still be looked up.
    if why and len(record["speeches"]) < len(chair.order()):
        raise ValueError(why)
    settings = {
        "model": args.model or clerk.DEFAULT_CLERK,
        "effort": args.effort or clerk.DEFAULT_CLERK_EFFORT,
    }
    clerk.check_settings(settings)
    default = f"findings/{Path(args.path).stem}.{settings['model']}.json"
    cli._printable_path(args.out or default, "for the findings", "Name another file with --out.")
    path = cli._new_file(args.out, Path(default), "findings")
    if path.exists():
        raise ValueError(
            f"{printer.path(path)} already exists. Carry an unfinished file on with --resume, or "
            "name another file with --out. A file is never replaced."
        )
    cli._probe(path, "findings")
    started = datetime.now(UTC) if now is None else now
    sheet = findings.new_file(
        record,
        Path(args.path).read_bytes(),
        cli.record_name(args.path),
        settings,
        provenance=provenance,
        started=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        claims=[],
        asked=[],
    )
    return sheet, path, record


def _to_resume(
    args: argparse.Namespace, provenance: str
) -> tuple[dict[str, Any], Path, dict[str, Any], bytes]:
    """An unfinished findings file, where it is, its record, and its bytes as they were read.
    Raises ValueError with plain words."""
    if args.path or args.model or args.effort or args.out:
        raise ValueError(RESUME_KEEPS_ITS_SETTINGS)
    cli._printable_path(args.resume, "with --resume", "Move or rename it, then carry it on.")
    sheet, record, on_disk = _checked(args.resume, args.record)
    if not findings.unfinished(sheet):
        raise ValueError(
            f"Every claim in {printer.path(args.resume)} has been looked up.\n"
            f"Print it with: {_command('findings', args.resume, args.record)}"
        )
    if sheet["provenance"] != provenance:
        raise ValueError("A stand-in's findings and live ones do not go in one file.")
    if sheet["clerk"]["instructions"] != clerk.instructions_sha256():
        raise ValueError(
            "The clerk's instructions have changed since this file was begun, so it is not "
            "carried on. Begin a new one with --out."
        )
    cli._probe(Path(args.resume), "findings")
    return sheet, Path(args.resume), record, on_disk


def _checked(path: str, record_path: str | None) -> tuple[dict[str, Any], dict[str, Any], bytes]:
    """A findings file and its record, both checked, and the file's bytes. Raises ValueError with
    plain words."""
    try:
        on_disk = Path(path).read_bytes()  # read once, so a later change is always noticed
        sheet = findings.read(on_disk)
        named = record_path or str(sheet["record"]["file"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        said = f"Could not read findings from {printer.path(path)}: {cli._why(error)}."
        raise ValueError(said) from error
    try:
        record = cli._load_checked(named)
        record_bytes = Path(named).read_bytes()
    except (OSError, ValueError) as error:
        raise ValueError(f"{error}\nName the sitting's record with --record.") from error
    found = findings.faults(sheet, record, record_bytes, findings.pages_folder(path))
    if not cli._writable(sheet):
        found.append(cli.NOT_UTF8)
    if found:
        listed = "\n".join(f"  {fault}" for fault in found)
        raise ValueError(f"The findings in {printer.path(path)} do not hold:\n{listed}")
    return sheet, record, on_disk


# --- cbc findings and cbc exam ------------------------------------------------------------------


def _findings(args: argparse.Namespace, out: TextIO) -> int:
    try:
        sheet, _, _ = _checked(args.path, args.record)
    except ValueError as error:
        print(cli._message(str(error)), file=out)
        return 1
    findings.show(sheet, out, reports=args.reports)
    here, cited = findings.pages_here(sheet, findings.pages_folder(args.path))
    said = f"The file holds. Pages cited: {cited}. Kept here, and checked again: {here}."
    print("\n" + cli._fill(said), file=out)
    if findings.unfinished(sheet):
        print(f"Carry on with: {_command('clerk --resume', args.path, args.record)}", file=out)
    return 0


def _exam(args: argparse.Namespace, out: TextIO) -> int:
    """0: passed. 1: not passed. 2: the file cannot be marked."""
    try:
        sheet, _, _ = _checked(args.path, args.record)
        name = exam.which(sheet["record"]["sha256"])
        if name is None:
            raise ValueError(f"{printer.path(args.path)} was not made from an exam sitting.")
        if sheet["clerk"]["instructions"] != exam.FROZEN["clerk instructions"]:
            raise ValueError(
                f"{printer.path(args.path)} was made under other instructions than the frozen "
                "ones, so its marks would not be this exam's."
            )
        left = findings.unfinished(sheet)
        if left:
            raise ValueError(
                f"The exam is not finished: {printer.counted(left, 'claim')} not looked up yet.\n"
                f"Finish it first with: {_command('clerk --resume', args.path, args.record)}"
            )
    except ValueError as error:
        print(cli._message(str(error)), file=out)
        return 2
    path = args.key or exam.EXAMS[name][1]
    try:
        key = exam.load_key(name, path)
    except (OSError, ValueError) as error:
        said = f"Could not read the exam's key from {printer.path(path)}: {cli._why(error)}."
        print(cli._message(said), file=out)
        return 2
    marks = exam.mark(sheet, key)
    exam.show(name, sheet, marks, out)
    return 0 if exam.passed(marks) else 1
