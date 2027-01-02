"""The command line: hold a sitting, replay or check a record, and judge it blind.

The clerk's commands are in desk.py, the Book of Precedent's in shelf.py and the hosted
chamber's in stage.py. All three use this module's helpers, so they are imported where they are
needed and not at the top.
"""

import argparse
import contextlib
import errno
import json
import math
import os
import re
import shlex
import sys
import tempfile
import textwrap
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, NoReturn, TextIO

import anthropic
import httpx2
from dotenv import load_dotenv

from cbc import chair, judge, printer, ruling
from cbc.chamber import (
    DEFAULT_EFFORT,
    DEFAULT_MAX_COST,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    EFFORTS,
    FALLBACK_TARGETS,
    MODELS_WITH_FALLBACK,
    ReplyLost,
    run_sitting,
)
from cbc.pricing import (
    PRICES,
    dollars,
    limit_to_finish,
    output_ceiling,
    request_cost,
    sitting_cost,
)
from cbc.record import WHAT_A_PIN_PROVES, begin, count_checks, load, new_record, verify
from cbc.seats import load_personas

NO_KEY = (
    "The CBC needs a Claude API key to hold a sitting.\n"
    "Copy .env.example to .env and paste your key into it,\n"
    "or set ANTHROPIC_API_KEY.\n"
    "Keys are made at https://platform.claude.com/settings/keys"
)
JUDGE_NO_KEY = NO_KEY.replace("to hold a sitting", "to judge a sitting")
NO_MOTION = 'Give the motion in quotes: cbc debate "This house would ..."'
RESUME_KEEPS_ITS_SETTINGS = (
    "--resume carries on with the motion and settings in the record. "
    "Leave out --hosted, --model, --effort, --chair, --no-fallbacks and --out, and --same, "
    "--reversed, --apart and --unseen."
)
RESUME_KEEPS_ITS_RULING = (
    "--resume carries on with the record and settings in the ruling file. Leave out the "
    "record, --model, --effort, --seed, --out, --max-tokens, --fallbacks and "
    "--let-a-speaker-judge. Name the record with --record only if it is not found from here."
)
# The lines between which a ruling file is printed when it can be written nowhere else.
RESCUE_BEGINS = "----- the ruling file begins on the next line -----"
RESCUE_ENDS = "----- the ruling file ended on the line before -----"
# The words before a command the reader is to copy. A line that starts with one is printed
# whole, on a line of its own: it is the one kind of line that may pass printer.WIDTH.
COMMAND_LABELS = (
    "Carry on with:",
    "Carry on with a higher limit:",
    "Carry it on with:",
    "Print it with:",
    "Print it again with:",
    "Print them again with:",
    "Finish it first with:",
    "Replay it with:",
    "Move it with:",
    "Enter it with:",
    "Set it up with:",
    "Look at it with:",
)
# Shown when the API refuses a sitting's first request outright. These are the two parts of
# a request's shape that can be changed from the command line.
TWO_SWITCHES = (
    "Two switches change the shape of the request: --chair user sends the Chair's call in "
    "the user turn, and --no-fallbacks leaves out the server-side fallback."
)


class _Parser(argparse.ArgumentParser):
    """A parser whose refusals are wrapped at the width every other line keeps."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        said = f"{self.prog}: {message}"
        self.exit(2, textwrap.fill(said, printer.WIDTH, break_on_hyphens=False) + "\n")


def _seed(text: str) -> int:
    """A seed for the blind keys: a whole number of 0 or more, as the record's own seeds are."""
    try:
        seed = int(text)
    except ValueError:
        seed = -1
    if seed < 0:
        said = f"the seed must be a whole number of 0 or more, not {text}"
        raise argparse.ArgumentTypeError(said)
    return seed


class _Help(argparse.HelpFormatter):
    """Help text within the width every other line keeps, whatever the terminal's width,
    and never broken inside a flag or a model's name."""

    def __init__(self, prog: str) -> None:
        super().__init__(prog, width=printer.WIDTH)

    def _split_lines(self, text: str, width: int) -> list[str]:
        return textwrap.wrap(" ".join(text.split()), width, break_on_hyphens=False)

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        return textwrap.fill(
            " ".join(text.split()),
            width,
            initial_indent=indent,
            subsequent_indent=indent,
            break_on_hyphens=False,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="cbc",
        formatter_class=_Help,
        description=(
            "The CBC, a Chatbot Congress: Broad, Cicero and Omnibus debate a motion on Claude. "
            "Each speaker is handed every earlier speech, and the sentences a speaker points "
            "at are read back from the record under the speech."
        ),
        epilog=WHAT_A_PIN_PROVES,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    debate = commands.add_parser(
        "debate",
        formatter_class=_Help,
        help="hold a sitting on a motion, and record it",
        description="Hold a sitting on a motion: nine speeches, streamed here and recorded.",
    )
    debate.add_argument("motion", nargs="?", help="the motion to debate, in quotes")
    from cbc import desk, hosted, shelf, stage

    debate.add_argument(
        "--hosted",
        action="store_true",
        help=(
            "hold it on Claude Managed Agents, where the speakers run as agents on Anthropic's "
            "side (beta; set it up first with cbc hosted setup)"
        ),
    )
    debate.add_argument(
        "--model",
        help=(
            f"the Claude model that plays every speaker (default: {DEFAULT_MODEL}; with "
            f"--hosted: {hosted.DEFAULT_MODEL})"
        ),
    )
    debate.add_argument(
        "--effort",
        choices=EFFORTS,
        help=f"how hard the model works on each speech (default: {DEFAULT_EFFORT})",
    )
    debate.add_argument(
        "--out",
        metavar="PATH",
        help="the .json file the record is saved in (default: sittings/<UTC date>-<the "
        "motion>.json)",
    )
    debate.add_argument(
        "--resume",
        metavar="PATH",
        help="carry on a sitting that stopped, from its record, with the settings in it",
    )
    debate.add_argument(
        "--max-cost",
        type=float,
        metavar="D",
        help=(
            "stop before a speech once the sitting's estimated cost has reached this many "
            f"dollars (default: {DEFAULT_MAX_COST:.2f}); with --hosted, the cap Anthropic holds "
            f"on the whole sitting (default: {hosted.DEFAULT_CAP / 100:.2f})"
        ),
    )
    debate.add_argument(
        "--chair",
        choices=chair.CHAIRS,
        help=(
            "how the Chair's call is sent: as a system message after the papers, or as the "
            "last text of the user turn (default: system)"
        ),
    )
    debate.add_argument(
        "--no-fallbacks",
        action="store_true",
        help="do not ask the API to run a declined request again on another model",
    )

    shelf.add_question_flags(debate)
    debate.add_argument(
        "--unseen",
        action="store_true",
        help=(
            "keep the Book's past ruling on this question from the speakers, to compare; the "
            "record says so"
        ),
    )

    replay = commands.add_parser(
        "replay",
        formatter_class=_Help,
        help="print a recorded sitting and its flow sheet",
        description="Print a recorded sitting and its flow sheet. No API key, no network.",
    )
    replay.add_argument("path", help="the record file")
    replay.add_argument(
        "--standing",
        action="store_true",
        help="list in full every sentence of the openings and rebuttals that nobody else read back",
    )

    check = commands.add_parser(
        "verify",
        formatter_class=_Help,
        help="check every pin of a record against the record itself",
        description=(
            "Check a record: its sentences, its numbering, and every pin against the paper "
            f"it points at. No API key, no network. {WHAT_A_PIN_PROVES}"
        ),
    )
    check.add_argument("path", help="the record file")

    picture = commands.add_parser(
        "draw",
        formatter_class=_Help,
        help="draw who points at whose words, as a picture",
        description=(
            "Draw recorded sittings as an SVG picture: every speech as wide as its words, and an "
            "arc from every pin back to the sentence it names. No API key, no network. "
            f"{WHAT_A_PIN_PROVES}"
        ),
    )
    picture.add_argument("paths", nargs="+", metavar="RECORD", help="a record file")
    picture.add_argument("--out", required=True, metavar="PATH", help="the .svg file to write")
    picture.add_argument("--dark", action="store_true", help="draw it for a dark page")
    picture.add_argument(
        "--over", action="store_true", help="write over the picture if it is there already"
    )

    gallery = commands.add_parser(
        "gallery",
        formatter_class=_Help,
        help="make the web page on which anyone can watch the recorded debates",
        description=(
            "Make a web page out of the records in sittings/, with the judge's rulings, the Book "
            "and the clerk's findings. Every file is checked first, and one that does not hold "
            "stops it. Run it from the repository's own folder. No API key, no network."
        ),
    )
    gallery.add_argument("folder", metavar="FOLDER", help="the folder to write the page into")
    gallery.add_argument(
        "--over", action="store_true", help="write into the folder even if it holds files already"
    )

    bench = commands.add_parser(
        "judge",
        formatter_class=_Help,
        help="judge a recorded sitting blind, three times, with the seats swapped once",
        description=(
            "Judge a finished sitting by the frozen rubric. The speakers are hidden behind "
            "Seats A, B and C by a key seeded from the record's own bytes, unless --seed is "
            "given. The judge rules under that key, "
            "again under a second key that moves every speaker to a new seat, and once more "
            "under the first key, as a control. The ruling file is saved after every ruling. "
            "The default judge, Claude Opus 5.6, needs 30-day data retention; under zero data "
            "retention, use --model claude-opus-5-5."
        ),
    )
    bench.add_argument("path", nargs="?", help="the record file of a live, finished sitting")
    bench.add_argument(
        "--model", help=f"the Claude model that judges (default: {judge.DEFAULT_JUDGE})"
    )
    bench.add_argument(
        "--effort",
        choices=EFFORTS,
        help=f"how hard the judge works (default: {judge.DEFAULT_JUDGE_EFFORT})",
    )
    bench.add_argument(
        "--seed",
        type=_seed,
        help=(
            "the seed of the blind keys, a whole number of 0 or more (default: drawn from the "
            "record's own bytes)"
        ),
    )
    bench.add_argument(
        "--out",
        metavar="PATH",
        help=(
            "where the ruling file is saved: for a live record, a .json file directly in "
            "rulings/ (default: rulings/<record name>.<judge model>.json)"
        ),
    )
    bench.add_argument(
        "--resume",
        metavar="RULING_FILE",
        help="carry on an unfinished ruling file, with the record and settings in it",
    )
    bench.add_argument(
        "--record",
        metavar="PATH",
        help=(
            "with --resume: the record that was judged, when the name the ruling file keeps "
            "for it is not found from this folder"
        ),
    )
    bench.add_argument(
        "--max-cost",
        type=float,
        default=DEFAULT_MAX_COST,
        metavar="D",
        help=(
            "stop before any request, a retry included, once the estimated cost has reached "
            "this many dollars (default: %(default).2f)"
        ),
    )
    bench.add_argument(
        "--max-tokens",
        type=int,
        metavar="N",
        help=(
            "the most one answer may write, thinking included; a retry after a reply cut off "
            f"at this limit gets twice as much, up to {judge.MOST_RETRY_TOKENS:,} "
            f"(default: {judge.DEFAULT_JUDGE_MAX_TOKENS:,})"
        ),
    )
    bench.add_argument(
        "--fallbacks",
        action="store_true",
        help=(
            "let the API run a declined request again on another model; off by default, "
            "because a ruling made by another model cannot be compared with the judge's"
        ),
    )
    bench.add_argument(
        "--let-a-speaker-judge",
        action="store_true",
        help="let a model that spoke in the sitting judge it (refused by default)",
    )

    sheet = commands.add_parser(
        "ruling",
        formatter_class=_Help,
        help="print a ruling file and what the seat swap showed",
        description=(
            "Print a ruling file and check it: the keys, the score sheets side by side, "
            "whether the named speaker survived the swap and held under the same key. "
            "No API key, no network."
        ),
    )
    sheet.add_argument("path", help="the ruling file")
    sheet.add_argument(
        "--reasons", action="store_true", help="print the judge's reason for every score"
    )
    sheet.add_argument(
        "--record",
        metavar="PATH",
        help="the record that was judged (default: the path the ruling file names)",
    )

    count = commands.add_parser(
        "tally",
        formatter_class=_Help,
        help="count what several ruling files show, as the judging plan reports it",
        description=(
            "Count what several ruling files show, as the judging plan reports it: in how many "
            "sittings the named speaker survived the swap and held under the same key, how far "
            "the scores moved, and how often the winner was the top scorer. A file counts only "
            "if it was judged by the model named with --judge, at the effort named with "
            "--effort, by a judge that did not speak in the sitting, under the frozen rubric "
            "and with the judge's frozen instructions, and its record, when it is found from "
            "here, is the one judged. Of the files on one sitting (one motion, started at one "
            "time) that pass the judge, effort and rubric checks, only the one judged first can "
            "count, and only if it passes its checks, holds all three rulings and judges a "
            "motion on the docket. Copies of that first judging (begun at one time, with one "
            "seed) are one judging: if each copy's rulings begin the longest copy's, the "
            "longest counts, and if two copies differ the sitting is listed apart. A later "
            "judging never counts, whether its copies agree or differ. Any other file is "
            "listed apart with its reason, whatever order the files are named in. A pair that "
            "holds a ruling made by a fallback for the judge has no verdict. No API key, no "
            "network."
        ),
    )
    count.add_argument("paths", nargs="+", metavar="RULING_FILE", help="the ruling files")
    count.add_argument(
        "--judge",
        metavar="MODEL",
        default=judge.DEFAULT_JUDGE,
        help="the judge model whose rulings are counted (default: %(default)s)",
    )
    count.add_argument(
        "--effort",
        choices=EFFORTS,
        default=judge.DEFAULT_JUDGE_EFFORT,
        help="the effort the counted rulings were judged at (default: %(default)s)",
    )
    count.add_argument(
        "--docket",
        metavar="PATH",
        default="docket/motions.md",
        help="the frozen docket the motions are checked against (default: %(default)s)",
    )

    desk.add_commands(commands, _Help)
    shelf.add_commands(commands, _Help)
    stage.add_commands(commands, _Help)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    client: Any = None,
    out: TextIO | None = None,
    now: datetime | None = None,
) -> int:
    """Run one command. Returns the exit code.

    0: done, or a sitting or a judging stopped at its cost limit.
    1: replay, verify or ruling given a file that does not hold or cannot be read; judge given
    a record file it cannot open; a sitting or a judging cut off by an error or stopped by
    hand, or a ruling that was paid for but could not be saved; tally given no file that counts.
    2: no usable key, or a command that cannot be run as given, such as a record that is not
    JSON or does not hold given to debate --resume or to judge, or a docket that is not the
    frozen one.

    A client handed in here is a stand-in, and the record it makes is marked as one. Only a
    client this function makes for itself, for the real API, makes a live record.

    When the reader of the screen has gone, as when it is piped into head, the command ends
    with exit code 1 and no traceback.
    """
    try:
        code = _run(argv, client=client, out=out, now=now)
        if out is None and sys.stdout is not None:  # None: stdout was closed when Python began
            sys.stdout.flush()  # here, so a reader that has gone is found inside this try
        return code
    except BrokenPipeError:
        # As the Python documentation recommends: point stdout at devnull, so that Python's
        # own flush at exit finds nowhere to fail. Only stdout itself is pointed elsewhere,
        # never the file behind a stream that was handed in.
        if out is None:
            with contextlib.suppress(AttributeError, OSError, ValueError):
                target = sys.stdout.fileno()
                os.dup2(os.open(os.devnull, os.O_WRONLY), target)
        return 1


def _run(
    argv: Sequence[str] | None,
    *,
    client: Any,
    out: TextIO | None,
    now: datetime | None,
) -> int:
    """The command itself, as main() describes it."""
    if out is None:
        # A file name that is not UTF-8 reaches Python as lone surrogates, which a terminal
        # that is strict about UTF-8 refuses to print. They are printed as escapes instead, so
        # no line fails after a request has been paid for.
        with contextlib.suppress(AttributeError, ValueError):
            sys.stdout.reconfigure(errors="backslashreplace")
    out = sys.stdout if out is None else out
    args = build_parser().parse_args(argv)
    if getattr(args, "max_cost", None) is not None and not (
        math.isfinite(args.max_cost) and args.max_cost >= 0
    ):
        print(f"--max-cost must be a number of dollars, 0 or more; got {args.max_cost}.", file=out)
        return 2
    if getattr(args, "max_cost", None) is not None:
        args.max_cost += 0.0  # -0 becomes 0, so it is never printed as $-0.00
    if args.command == "replay":
        return _replay(args.path, out, standing=args.standing)
    if args.command == "verify":
        return _verify(args.path, out)
    if args.command == "draw":
        return _draw(args, out)
    if args.command == "gallery":
        return _gallery(args, out)
    if args.command == "ruling":
        return _ruling(args.path, out, reasons=args.reasons, record=args.record)
    if args.command == "judge":
        return _judge(args, client, out, now)
    if args.command == "tally":
        return _tally(args.paths, args.docket, args.judge, args.effort, out)
    if args.command in ("clerk", "findings", "exam"):
        from cbc import desk

        return desk.run(args, client, out, now)
    if args.command == "book":
        from cbc import shelf

        return shelf.run(args, out)
    if args.command == "hosted":
        from cbc import stage

        return stage.run(args, client, out)
    return _debate(args, client, out, now)


def _debate(args: argparse.Namespace, client: Any, out: TextIO, now: datetime | None) -> int:
    load_dotenv()
    personas = load_personas()
    # Only a client made here, for the real API, is live. One handed in is a stand-in.
    provenance = "live" if client is None else "stand-in"
    try:
        if args.resume:
            record, path = _record_to_resume(args), Path(args.resume)
        else:
            record, path = _fresh_record(args, personas, provenance, now)
    except ValueError as error:
        print(_message(str(error)), file=out)
        return 2
    if out is None:  # stdout was closed when Python began: no speech could be shown, so none
        return 1  # is asked for
    if args.resume:
        return _hold(args, client, record, path, personas, provenance, out)
    try:
        _hold_a_place(record, path)
    except ValueError as error:
        print(_message(str(error)), file=out)
        return 2
    try:
        return _hold(args, client, record, path, personas, provenance, out)
    finally:
        # A hosted sitting with a session open can be carried on before its first speech.
        if not record["speeches"] and not record.get("hosted", {}).get("session"):
            path.unlink(missing_ok=True)


def _hold_a_place(record: dict[str, Any], path: Path) -> None:
    """Write the record of a sitting about to begin, so that no other sitting takes its name.
    Raises ValueError in plain words.

    A sitting is known by its motion and the second it began, so another on this motion begun
    in the same second would later count as the same one."""
    try:
        begin(record, path)
    except FileExistsError:
        raise ValueError(_is_there_already(path)) from None
    except OSError as error:
        raise ValueError(f"{printer.path(path)} could not be written: {_why(error)}.") from error
    for other in sorted(path.parent.glob("*.json")):
        if other.name == path.name:
            continue
        try:
            held = load(other)
            same = (held["motion"], held["started"]) == (record["motion"], record["started"])
        except (OSError, KeyError, TypeError, ValueError, RecursionError):
            continue
        if same:
            path.unlink(missing_ok=True)
            raise ValueError(
                f"The sitting in {printer.path(other)} is on this motion and began in this very "
                "second, so the two would count as one. Nothing was sent or spent. Run the "
                "command again."
            )


def _is_there_already(path: Path) -> str:
    return (
        f"{printer.path(path)} already exists. Carry a stopped sitting on with --resume, "
        "or name another file with --out."
    )


def _hold(
    args: argparse.Namespace,
    client: Any,
    record: dict[str, Any],
    path: Path,
    personas: dict[str, str],
    provenance: str,
    out: TextIO,
) -> int:
    """Hold a sitting whose record is ready, and say how it ended."""
    from cbc import shelf, stage

    if "hosted" in record:
        return stage.hold(args, client, record, path, personas, provenance, out)
    if client is None:
        client = anthropic.Anthropic()

    max_cost = DEFAULT_MAX_COST if args.max_cost is None else args.max_cost
    print(ceiling(record, max_cost), file=out)
    for warning in shelf.before_it_spends(record):
        print(_fill(warning), file=out)
    print(file=out)
    try:
        finished = run_sitting(
            client, record, path, personas, out, provenance=provenance, max_cost=max_cost
        )
    except ValueError as error:
        print(f"This sitting cannot be held: {error}.", file=out)
        return 2
    except TypeError as error:
        # The SDK raises this before any request when it finds no key at all.
        if "authentication" not in str(error):
            raise
        print(f"\n{NO_KEY}", file=out)
        return 2
    except anthropic.AuthenticationError as error:
        print(_refused_key(error, NO_KEY), file=out)
        return 2
    except (anthropic.APIConnectionError, httpx2.RequestError, ReplyLost):
        print("\nThe connection to Claude was lost before the speech was whole.", file=out)
        return _cut_off(record, path, out)
    except anthropic.APIStatusError as error:
        # Rate limits, a reached spend limit, an unknown model name, a server fault.
        print(f"\nClaude replied with an error: {error.message}", file=out)
        if isinstance(error, anthropic.BadRequestError) and not record["speeches"]:
            print(TWO_SWITCHES, file=out)
        return _cut_off(record, path, out)
    except KeyboardInterrupt:
        print("\nStopped.", file=out)
        return _cut_off(record, path, out)

    where = shlex.quote(str(path))
    if finished:
        said = f"\nThe record is in {printer.path(path)}.\nReplay it with: cbc replay {where}"
        print(_message(said), file=out)
    elif record["speeches"]:
        # What was spent, plus the most the speeches to come can cost to write; with no listed
        # price, another default allowance, so the command offered carries the sitting on.
        settings = record["settings"]
        most = output_ceiling(settings["model"], settings["max_tokens"])
        spent, _ = sitting_cost(record["speeches"])
        to_come = len(chair.order()) - len(record["speeches"])
        limit = limit_to_finish(spent, DEFAULT_MAX_COST if most is None else most * to_come)
        command = f"cbc debate --resume {where} --max-cost {limit:.2f}"
        print(f"Carry on with a higher limit: {command}", file=out)
    else:
        print("No speech was recorded, so no file was written.", file=out)
    return 0


def _fresh_record(
    args: argparse.Namespace, personas: dict[str, str], provenance: str, now: datetime | None
) -> tuple[dict[str, Any], Path]:
    """A new record and the path it will be saved to. Raises ValueError with plain words."""
    if not (args.motion or "").strip():
        raise ValueError(NO_MOTION)
    if args.out:
        why = _unprintable(args.out)
        if why:
            raise ValueError(
                f"The record's name given with --out {why}, so it could not be printed in a "
                "command to copy. Name another file with --out."
            )
        # The Book looks for sittings among the .json files directly in sittings/. One saved
        # under another kind of name, or in a folder below it, would never be named.
        folder, saved = _followed("sittings"), _followed(args.out)
        if not saved.name.endswith(".json") or folder in saved.parent.parents:
            raise ValueError(
                "The record's name given with --out must end in .json, and one in sittings/ must "
                "be directly in it, where cbc book check looks. Name another file with --out."
            )
    from cbc import hosted, shelf, stage

    if args.hosted:
        stage.check_flags(args)
    started = datetime.now(UTC) if now is None else now
    if args.out:
        path = Path(args.out)
    else:
        path = default_path(args.motion, started, args.unseen, args.hosted)
    if path.exists():
        raise ValueError(_is_there_already(path))
    book = shelf.for_a_sitting(args, provenance)
    if args.hosted:
        road = {
            "model": args.model or hosted.DEFAULT_MODEL,
            "max_tokens": None,  # an agent takes no limit on one reply; the cap holds them all
            "chair": hosted.CHAIR,
            "fallbacks": False,
            "hosted": stage.new_part(args, book),
        }
    else:
        road = {
            "model": args.model or DEFAULT_MODEL,
            "max_tokens": DEFAULT_MAX_TOKENS,
            "chair": args.chair or "system",
            "fallbacks": not args.no_fallbacks,
        }
    record = new_record(
        args.motion,
        personas,
        provenance=provenance,
        started=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        effort=args.effort or DEFAULT_EFFORT,
        book=book,
        **road,
    )
    return record, path


def _followed(path: str) -> Path:
    """Where a path leads, with its links followed. Raises ValueError when they go round in a
    circle: Path.resolve says so in Python 3.12 and no longer does in 3.13."""
    led = os.path.realpath(path)
    try:
        os.path.realpath(led, strict=True)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError(
                f"{printer.path(path)} could not be followed: it goes through a loop of links. "
                "Name another file with --out."
            ) from error
    return Path(led)


def default_path(
    motion: str, started: datetime, unseen: bool = False, hosted: bool = False
) -> Path:
    """Where a new sitting is saved unless --out says otherwise: named by day and motion, and
    marked when it is hosted and when the Book's past ruling is kept from its speakers."""
    slug = re.sub(r"[^a-z0-9]+", "-", motion.lower()).strip("-")[:60].rstrip("-")
    mark = ("-hosted" if hosted else "") + ("-unseen" if unseen else "")
    return Path("sittings") / f"{started:%Y-%m-%d}-{slug or 'motion'}{mark}.json"


def _record_to_resume(args: argparse.Namespace) -> dict[str, Any]:
    """The record a stopped sitting left, checked. Raises ValueError with plain words."""
    of_the_book = args.same or args.reversed or args.apart or args.unseen
    of_the_road = args.hosted or args.chair or args.no_fallbacks
    if args.model or args.effort or args.out or of_the_road or of_the_book:
        raise ValueError(RESUME_KEEPS_ITS_SETTINGS)
    _printable_path(args.resume, "with --resume", "Move or rename it, then carry it on.")
    record = _load_checked(args.resume)
    if args.motion and args.motion != record["motion"]:
        raise ValueError(f"The motion in {printer.path(args.resume)} is: {record['motion']}")
    from cbc import shelf

    shelf.to_carry_on(record)
    return record


def _load_checked(path: str) -> dict[str, Any]:
    """Read a record and check it. Raises ValueError, in plain words, if it does not hold."""
    try:
        record = load(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        if isinstance(error, UnicodeDecodeError):
            why = "it is not UTF-8 text"
        else:
            why = error.strerror or error if isinstance(error, OSError) else error
        raise ValueError(f"Could not read a record from {printer.path(path)}: {why}.") from error
    faults = verify(record)
    if not _writable(record):
        faults.append(NOT_UTF8)
    if faults:
        listed = "\n".join(f"  {fault}" for fault in faults)
        raise ValueError(f"The record in {printer.path(path)} does not hold:\n{listed}")
    return record


# A record or a ruling file can hold, as a JSON escape, half of a UTF-16 surrogate pair: text
# that no file written as UTF-8 can hold. A ruling made from it could be paid for and then
# not saved, so such a file is refused before any request.
NOT_UTF8 = "it holds text that cannot be written as UTF-8"


def _writable(value: Any) -> bool:
    """Whether a value read from JSON can be written again as UTF-8."""
    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def ceiling(record: dict[str, Any], max_cost: float) -> str:
    """What a sitting can cost, in plain words, printed before its first request."""
    settings = record["settings"]
    to_come = len(chair.order()) - len(record["speeches"])
    lines = [f"{printer.counted(to_come, 'speech', 'speeches')} to come, on {settings['model']}."]
    most = output_ceiling(settings["model"], settings["max_tokens"])
    if most is None:
        lines.append(
            f"There is no listed price for {settings['model']}, so no cost can be estimated "
            "and --max-cost cannot stop this sitting."
        )
    else:
        lines.append(
            f"Each may write up to {settings['max_tokens']:,} tokens, thinking included: at "
            f"most about ${most:.4f} a speech, plus what the model reads."
        )
        lines.append(
            f"The sitting stops before a speech once its estimated cost has reached "
            f"{dollars(max_cost)} (--max-cost), so it can pass that by one speech at most."
        )
    return "\n".join(textwrap.fill(line, printer.WIDTH, break_on_hyphens=False) for line in lines)


def _cut_off(record: dict[str, Any], path: Path, out: TextIO) -> int:
    """Say what was kept of a sitting that an error cut off, and how to carry it on."""
    held = len(record["speeches"])
    if held:
        kept = f"The record so far ({held} of {len(chair.order())} speeches) is kept in"
        print(
            _message(
                f"{kept} {printer.path(path)}.\n"
                f"Carry on with: cbc debate --resume {shlex.quote(str(path))}"
            ),
            file=out,
        )
    else:
        print("No speech was recorded, so no file was written.", file=out)
    return 1


def _replay(path: str, out: TextIO | None, *, standing: bool = False) -> int:
    try:
        record = _load_checked(path)
    except ValueError as error:
        print(_message(str(error)), file=out)
        return 1
    why = _unreplayable(record)
    if why:
        print(_fill(f"The record in {printer.path(path)} cannot be replayed: {why}."), file=out)
        return 1
    if out is None:  # stdout was closed when Python began: the reader has gone before a line
        return 1
    printer.replay(record, out, standing=standing)
    return 0


def _unreplayable(record: dict[str, Any]) -> str | None:
    """Why a record that passes verify() still cannot be printed, or None when it can.

    The record's check reads the speeches and their pins, not the list of seats that a replay
    prints at the top, nor whether each speech names its speaker and its round as text.
    """
    seats = record.get("seats")
    if (
        not isinstance(seats, list)
        or not seats
        or not all(
            isinstance(seat, dict)
            and isinstance(seat.get("name"), str)
            and isinstance(seat.get("school"), str)
            for seat in seats
        )
    ):
        return "it does not list its speakers, each with a name and a school"
    for number, speech in enumerate(record["speeches"], start=1):
        if not isinstance(speech.get("seat"), str) or not isinstance(speech.get("round"), str):
            return f"speech {number} names no speaker or no round"
        if not isinstance(speech.get("model"), str) or not isinstance(speech.get("usage"), dict):
            return f"speech {number} names no model or no usage"
    return None


def _verify(path: str, out: TextIO) -> int:
    try:
        record = _load_checked(path)
    except ValueError as error:
        print(_message(str(error)), file=out)
        return 1
    checks = count_checks(record)
    checked = printer.counted(checks["exact"] + checks["relocated"], "pin")
    speeches = printer.counted(len(record["speeches"]), "speech", "speeches")
    holds = (
        f"the record holds: {checked} checked ({checks['exact']} exact, "
        f"{checks['relocated']} relocated), {checks['unresolved']} unresolved, in {speeches}"
    )
    print(_fill(holds), file=out)
    if record["provenance"] == "stand-in":
        print(_fill(printer.STAND_IN_BANNER), file=out)
    return 0


def _draw(args: argparse.Namespace, out: TextIO) -> int:
    """Write the picture of one sitting or several, from records that hold."""
    from cbc import drawing

    try:
        records = [_load_checked(path) for path in args.paths]
    except ValueError as error:
        print(_message(str(error)), file=out)
        return 1
    target, where = Path(args.out), printer.path(args.out)
    if any(target.resolve() == Path(path).resolve() for path in args.paths):
        print(_message(f"{where} is one of the records, so no picture goes there."), file=out)
        return 2
    try:
        with target.open("w" if args.over else "x", encoding="utf-8", newline="\n") as file:
            file.write(drawing.draw(records, dark=args.dark))
    except FileExistsError:
        said = f"{where} is there already. To write over it, add --over."
        print(_message(said), file=out)
        return 2
    except OSError as error:
        print(_message(f"{where} could not be written: {_why(error)}."), file=out)
        return 1
    print(_message(f"The picture is in {where}."), file=out)
    return 0


def _in_the_way(target: Path, names: Iterable[str]) -> Path | None:
    """What stands where a file or a folder of the page is to be, and is the other of the two."""
    for path in (target / name for name in names):
        if path.is_dir():
            return path
        for folder in path.parents:
            if folder.exists():
                if not folder.is_dir():
                    return folder
                break
    return None


def _gallery(args: argparse.Namespace, out: TextIO) -> int:
    """Write the gallery's page, made from the repository this is run in."""
    from cbc import gallery

    try:
        made = gallery.make(Path())
    except ValueError as error:
        print(_message(str(error)), file=out)
        return 1
    target, where = Path(args.folder), printer.path(args.folder)
    try:
        root, there = Path().resolve(), target.resolve()
        inside = there.relative_to(root).parts[:1] if there.is_relative_to(root) else None
        if inside == () or inside and inside[0] in gallery.MADE_FROM:
            said = f"The page is made from {where}, so it cannot be written there."
            print(_message(f"{said} Choose a folder of its own, such as site."), file=out)
            return 2
        if target.is_dir() and any(target.iterdir()) and not args.over:
            said = f"{where} holds files already. To write the page into it, add --over."
            print(_message(said), file=out)
            return 2
        if (blocked := _in_the_way(target, made.files)) is not None:
            said = f"{where} could not be written: {printer.path(blocked)} is in the way."
            print(_message(said), file=out)
            return 1
        for name, held in made.files.items():
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(held)
    except OSError as error:
        print(_message(f"{where} could not be written: {_why(error)}."), file=out)
        return 1
    for reason in made.left_out:
        print(_message(f"Left out: {reason}."), file=out)
    exact = (
        "every one is exact" if made.exact == made.pointers else f"{made.exact:,} of them are exact"
    )
    held = f"{made.debates} debates with {made.pointers:,} pointers, and {exact}"
    print(_message(f"The page is in {where}. It holds {held}."), file=out)
    print("A browser will not open it straight from the disk.", file=out)
    served = f"uv run python -m http.server --directory {shlex.quote(args.folder)}"
    print(f"Look at it with: {served}", file=out)
    print("Then open http://localhost:8000 in your browser.", file=out)
    return 0


def _judge(args: argparse.Namespace, client: Any, out: TextIO, now: datetime | None) -> int:
    load_dotenv()
    provenance = "live" if client is None else "stand-in"
    try:
        if args.resume is not None:
            sheet, path, record, record_arg = _ruling_to_resume(args, provenance)
        else:
            sheet, path, record, record_arg = _fresh_ruling(args, provenance, now)
    except ValueError as error:
        print(_message(str(error)), file=out)
        return 2
    except OSError as error:
        said = f"Could not read a record from {printer.path(args.path)}: {_why(error)}."
        print(_message(said), file=out)
        return 1
    settings = sheet["judge"]
    rubric = judge.rubric_text()
    keys = judge.keys(sheet["seed"], judge.seat_names(record))
    to_come = keys[len(sheet["rulings"]) :]
    if args.fallbacks and settings["model"] not in MODELS_WITH_FALLBACK:
        print(_fill(no_fallback_here(settings["model"])), file=out)
    # What a file carried on has spent already counts against --max-cost; a new one has none.
    spent_before = ruling.cost(sheet)[0] if sheet["rulings"] else 0.0
    ceiling_said = judge_ceiling(record, to_come, settings, rubric, args.max_cost, spent_before)
    print(ceiling_said, file=out)
    # Whether a request is out: one sent and not listed is said to be in no file, however the
    # run stops.
    flight = judge.Flight()
    if client is None:
        client = anthropic.Anthropic(middleware=[watching(flight)])
    # The rulings in the file on disk. A ruling is counted only once ruling.save has returned,
    # so a ruling that was paid for but not saved is never said to be kept.
    saved = len(sheet["rulings"])
    in_flight: list[dict[str, Any]] = []
    stop = Stop(sheet, path, record_arg, out)
    try:
        for number in range(saved, ruling.RULINGS):
            ordinal = ruling.ORDINALS[number]
            spent, _ = ruling.cost(sheet)
            if spent >= args.max_cost:
                stopped = (
                    f"Stopped before the {ordinal} ruling: the estimated cost has reached "
                    f"{dollars(args.max_cost)} (--max-cost)."
                )
                print("\n" + _fill(stopped), file=out)
                # With no estimate (a fallback model has no listed price), another default
                # allowance on top of what was spent: the command offered must carry on.
                rest = judge_worst(record, keys[number:], settings, rubric)
                limit = limit_to_finish(spent, DEFAULT_MAX_COST if rest is None else rest)
                stop.say(saved, [], higher_limit=limit, cut_off=flight.lost > 0)
                return 0
            print(f"\nThe judge is reading the sitting under the {ordinal} key...", file=out)
            in_flight = []
            made = judge.rule(
                client,
                record,
                keys[number],
                settings,
                rubric,
                remaining=args.max_cost - spent,
                asked=in_flight,
                flight=flight,
            )
            sheet["rulings"].append(made)
            in_flight = []
            try:
                # A new judging's first save replaces nothing: another run of the same
                # judging may have saved a file there meanwhile.
                ruling.save(sheet, path, replace=saved > 0)
            except (OSError, ValueError) as error:  # ValueError: text UTF-8 cannot hold
                where = printer.path(path)
                if isinstance(error, FileExistsError):
                    said = (
                        f"The ruling file could not be saved to {where}. Another run saved a "
                        "file there while this one was judging."
                    )
                    # When that run's judging was begun first, the tally counts it, never
                    # this one, so this one is not to be carried on.
                    stop.earlier = _earlier_on_disk(path, sheet)
                else:
                    said = f"The ruling file could not be saved to {where}: {_why(error)}."
                print("\n" + _fill(said), file=out)
                stop.say(saved, [], rescue=True, cut_off=flight.lost > 0)
                return 1
            saved += 1
            state = made["state"]
            if ruling.stopped_at_cost(made):
                state += f": {judge.STOPPED_AT_COST}"
            print(f"  {state}", file=out)
    except TypeError as error:
        # The SDK raises this before any request when it finds no key at all.
        if "authentication" not in str(error):
            raise
        print(f"\n{JUDGE_NO_KEY}", file=out)
        stop.say(saved, in_flight)
        return 2
    except anthropic.AuthenticationError as error:
        print(_refused_key(error, JUDGE_NO_KEY), file=out)
        stop.say(saved, in_flight)
        return 2
    except (anthropic.APIConnectionError, httpx2.RequestError, judge.ReplyLost):
        print("\nThe connection to Claude was lost before the ruling was whole.", file=out)
        # A request that never reached Claude (no connection was made) was never sent.
        stop.say(saved, in_flight, cut_off=flight.sent or flight.lost > 0)
        return 1
    except anthropic.APIStatusError as error:
        print("\n" + _fill(f"Claude replied with an error: {_api_message(error)}"), file=out)
        if isinstance(error, anthropic.BadRequestError) and "retention" in str(error).lower():
            print(_fill(retention_hint(settings["model"])), file=out)
        # An error event in a stream that had begun ends a request that may have been charged.
        stop.say(saved, in_flight, cut_off=flight.streaming or flight.lost > 0)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.", file=out)
        on_disk = _saved_on_disk(path, sheet, saved)
        stop.say(on_disk, in_flight, rescue=True, cut_off=flight.sent or flight.lost > 0)
        return 1

    print(file=out)
    ruling.show(sheet, out, path=path, record_path=record_arg)
    done = (
        f"\nThe ruling file is in {printer.path(path)}.\n"
        f"Print it again with: {_print_command(path)}"
    )
    reminder = _rescue_reminder(path, sheet)
    if reminder:
        done += "\n" + "\n".join(reminder)
    if flight.lost:
        done += "\n" + CUT_OFF
    print(_message(done), file=out)
    return 0


def _as_a_rescue(moved: Path) -> str:
    """The words that say a file found in rulings/ is a rescue moved in, when its name says so."""
    return ", as a rescue moved in is" if ".rescued" in moved.name else ""


def _found_in_rulings(moved: Path, record_arg: str | None) -> str:
    """What to say of a ruling file named for --resume that is not where it was named but is
    in rulings/ under the same name: the command its state calls for, carry on or print."""
    try:
        finished = not ruling.is_unfinished(ruling.load(moved))
    except (OSError, ValueError):
        finished = False  # carrying it on says what is wrong with it
    if finished:
        return (
            f"A file of that name is in rulings/{_as_a_rescue(moved)}, and it holds all "
            f"{ruling.RULINGS} rulings.\n"
            f"{_command('Print it with:', _print_command(moved), moved) or NO_COMMAND}"
        )
    command = ruling.carry_on_command(moved, record_arg)
    return (
        f"A file of that name is in rulings/{_as_a_rescue(moved)}. Carry it on from there.\n"
        f"{_command('Carry on with:', command, moved) or NO_COMMAND}"
    )


def watching(flight: judge.Flight) -> Callable[[Any, Any], Any]:
    """SDK middleware that keeps `flight` true to the wire. The SDK runs it once for each
    attempt at a request, its own retries included. An attempt is out from the moment it is
    sent. An error status (a 529, say) begins no reply and is not charged, so a stop while the
    SDK waits to try again finds no request out. An attempt whose connection was lost after
    it was sent may have been charged, even when the SDK sends it again and the resend is
    kept, so it is counted in `flight.lost`. An attempt that never connected was never sent.
    """

    def watch(request: Any, call_next: Callable[[Any], Any]) -> Any:
        flight.sent = True
        try:
            response = call_next(request)
        except anthropic.APIConnectionError as error:
            flight.sent = False
            if not isinstance(error.__cause__, (httpx2.ConnectError, httpx2.ConnectTimeout)):
                flight.lost += 1
            raise
        if response.http_response.status_code >= 400:
            flight.sent = False
        return response

    return watch


def no_fallback_here(model: str) -> str:
    """What to say when --fallbacks is given for a judge the API runs no fallback for. The
    ruling file still keeps the flag as it was given."""
    return f"{model} has no server-side fallback here, so --fallbacks changes nothing."


def retention_hint(model: str) -> str:
    """What to say when the API turns the judge away for data retention."""
    hint = (
        f"{model} needs 30-day data retention. Under zero data retention, judge with "
        "--model claude-opus-5-5."
    )
    if model == judge.DEFAULT_JUDGE:
        hint += " That departs from the plan's judge."
    return hint


def _api_message(error: anthropic.APIStatusError) -> str:
    """The words of an error the API sent: the message in its body, else the SDK's own."""
    body = error.body
    inner = body.get("error") if isinstance(body, dict) else None
    if isinstance(inner, dict) and isinstance(inner.get("message"), str):
        return inner["message"]
    return error.message


def _refused_key(error: anthropic.APIStatusError, no_key: str) -> str:
    """What the screen says when Claude refuses the key. Claude's own reason is printed too,
    because a key can be refused for more than one."""
    reason = _fill(f"Claude's own reason: {_api_message(error)}")
    return f"\nClaude did not accept the API key.\n{reason}\n{no_key}"


def _print_command(path: Path) -> str:
    return f"cbc ruling {shlex.quote(str(path))}"


def _saved_on_disk(path: Path, sheet: dict[str, Any], saved: int) -> int:
    """How many rulings are saved, when a stop by hand may have come part of the way through a
    save: the file on disk is read again, and counts only if it holds every ruling made."""
    if len(sheet["rulings"]) == saved:
        return saved
    try:
        on_disk = ruling.load(path)
    except (OSError, ValueError):
        return saved
    if isinstance(on_disk, dict) and on_disk.get("rulings") == sheet["rulings"]:
        return len(sheet["rulings"])
    return saved


# Its usage never came back, so neither the screen nor any ruling file counts it.
CUT_OFF = (
    "A request cut off on the way is counted in no ruling file, though it may have been charged."
)


class Stop:
    """What a judging that stops says: what it spent, what was kept, and how to carry it on."""

    def __init__(
        self, sheet: dict[str, Any], path: Path, record_arg: str | None, out: TextIO
    ) -> None:
        self.sheet, self.path, self.record_arg, self.out = sheet, path, record_arg, out
        # A file holding an earlier judging of the sitting by the same judge, found when this
        # run's first save met it: then this judging is never counted, and not carried on.
        self.earlier: Path | None = None

    def say(
        self,
        saved: int,
        in_flight: list[dict[str, Any]],
        *,
        higher_limit: float | None = None,
        rescue: bool = False,
        cut_off: bool = False,
    ) -> None:
        """`saved` counts the rulings in the file on disk. Any ruling made after them was paid
        for: with `rescue`, it is written to a rescue file, or printed if that fails too. With
        `cut_off`, a request's reply was cut off on the way: it is kept in no file."""
        sheet, path = self.sheet, self.path
        made = len(sheet["rulings"])
        where = printer.path(path)
        if in_flight:
            # Paid for, so kept in the file, where a run that carries it on counts them.
            sheet["unkept"] = [*sheet.get("unkept", []), *in_flight]
        unkept = self._keep_unkept(saved, in_flight)
        rescued: Path | None = None
        if rescue and made > saved:
            rescued = _rescue(sheet, path, self.out)
        lines = [_spent_line(sheet, [])] if _sent(sheet, []) else []
        if unkept:
            lines.append(unkept)
        if cut_off:
            lines.append(CUT_OFF)
        if made > saved:
            said = f"Ruling {made} was paid for but could not be saved in {where}."
            if saved:
                before = printer.counted(saved, "ruling")
                said += f" That file still holds the {before} made before it."
            lines.append(said)
            if rescued is not None:
                lines.append(
                    f"Every ruling made so far ({made} of {ruling.RULINGS}) is kept in "
                    f"{printer.path(rescued)} instead."
                )
                lines.append(self._next(rescued, made))
                lines += self._earlier_rescue()
                lines += self._move_new_rescue(rescued)
            else:
                # Saved under a rescue's own name, the file is reminded to be moved into
                # rulings/ by every screen that carries it on.
                name = _free_rescue_name(path)
                save_as = (
                    f"Save those lines as a file named {printer.path(name)}, never over {where}"
                )
                if made == ruling.RULINGS:
                    lines.append(
                        "Every ruling is printed above, between the two marker lines. "
                        f"{save_as}, then print it with cbc ruling and the file's name."
                    )
                else:
                    lines.append(
                        "Every ruling made so far is printed above, between the two marker "
                        f"lines. {save_as}, then carry it on with cbc judge --resume and the "
                        "file's name."
                    )
                lines += self._earlier_rescue()
                lines += self._move_new_rescue(name)
        elif saved:
            lines.append(
                f"The rulings saved so far ({saved} of {ruling.RULINGS}) are kept in {where}."
            )
            stopped = [
                number
                for number, made_ruling in enumerate(sheet["rulings"], start=1)
                if ruling.stopped_at_cost(made_ruling)
            ]
            for number in stopped:
                lines.append(
                    f"Ruling {number} was stopped at the cost limit before its retry. Carrying "
                    f"on makes the rulings still to come, but cannot ask ruling {number} again, "
                    "so a pair that holds it will have no verdict."
                )
            lines.append(self._next(path, saved, higher_limit=higher_limit))
            lines += _rescue_reminder(path, sheet)
        else:
            lines.append("No ruling was made, so no ruling file was written.")
        print(_message("\n".join(lines)), file=self.out)

    def _earlier_rescue(self) -> list[str]:
        """When the file this run carried on is itself a rescue outside rulings/, that it goes
        into rulings/ as well, with the command: a new rescue holds all it held, but it is
        kept too."""
        earlier = _rescue_reminder(self.path, self.sheet)
        if not earlier:
            return []
        said = (
            "The rescue this run carried on goes into rulings/ as well, under its own name: "
            f"{printer.path(self.path)}."
        )
        return [said, *(line for line in earlier if line != MOVE_INTO_RULINGS)]

    def _move_new_rescue(self, rescued: Path) -> list[str]:
        """The lines that say to move the rescue this run made into rulings/. After the lines
        on the rescue this run carried on, they name the new rescue, so "it" is never read as
        the one just named."""
        lines = _move_into_rulings(rescued)
        if lines and self._earlier_rescue():
            lines[0] = MOVE_NEW_RESCUE
        return lines

    def _keep_unkept(self, saved: int, in_flight: list[dict[str, Any]]) -> str | None:
        """Save the requests of a ruling that was not finished in the file on disk, when that
        file holds every ruling made, and say where their cost is kept; None when there were
        none."""
        if not in_flight:
            return None
        said = (
            f"The ruling under way had {printer.counted(len(in_flight), 'request')} come back "
            "whole and was not finished, so it is not kept."
        )
        if len(self.sheet["rulings"]) > saved:  # a rescue file holds them, with the rulings
            return said
        if not saved:
            return f"{said} No ruling was saved, so no ruling file holds its cost."
        where = printer.path(self.path)
        try:
            ruling.save(self.sheet, self.path)
        except (OSError, ValueError) as error:
            return (
                f"{said} Its cost could not be added to {where} ({_why(error)}), so a run that "
                "carries that file on does not count it against --max-cost."
            )
        return (
            f"{said} Its cost is kept in {where} with the rulings, so a run that carries the "
            "file on counts it against --max-cost."
        )

    def _next(self, where: Path, held: int, *, higher_limit: float | None = None) -> str:
        """The command to copy next: print the file if it is whole, else carry it on."""
        if held == ruling.RULINGS:
            return f"Print it with: {_print_command(where)}"
        if self.earlier is not None:
            return (
                "Do not carry it on: cbc tally counts only the first judging of a sitting, so "
                "carrying this one on would be paid for and never counted. The earlier "
                f"judging by the same judge is in {printer.path(self.earlier)}."
            )
        command = ruling.carry_on_command(where, self.record_arg)
        if higher_limit is not None:
            return f"Carry on with a higher limit: {command} --max-cost {higher_limit:.2f}"
        return f"Carry on with: {command}"


# The part a rescue adds to a ruling file's name: .rescued, or .rescued-2 and on.
_RESCUED = re.compile(r"(\.rescued(-[0-9]+)?)+(?=\.json$)")


def belongs(path: Path) -> Path:
    """Where the ruling file in `path` belongs: its own place, or, for a rescue file, the
    place of the ruling file it was rescued from, named without its .rescued part."""
    return path.with_name(_RESCUED.sub("", path.name))


def rescued_from(sheet: dict[str, Any], path: Path) -> Path | None:
    """The ruling file a rescue file in `path` was rescued from, as the command that rescued it
    named it (its "rescued_from"), or None when the file is no rescue: it names no such place,
    or names itself, or has lost the .rescued part of its name, as a rescue moved into its
    place has."""
    origin = sheet.get("rescued_from")
    if not isinstance(origin, str) or not origin or belongs(path) == path:
        return None
    if _same_file(origin, path):
        return None
    return Path(origin)


def in_rulings(path: str | Path) -> bool:
    """Whether a file is directly in a folder named rulings/, where `cbc tally rulings/*.json`
    finds it, whatever folder it is named from."""
    try:
        return Path(path).resolve().parent.name == "rulings"
    except (OSError, ValueError, RuntimeError):
        return False


MOVE_INTO_RULINGS = (
    "Move it into rulings/ under its own name, so the tally sees it. Nothing there is replaced."
)
MOVE_NEW_RESCUE = (
    "Move the new rescue into rulings/ too, under its own name, so the tally sees it. Nothing "
    "there is replaced."
)


def _move_into_rulings(rescued: Path) -> list[str]:
    """What every screen says of a rescue file outside rulings/: move it in, under its own
    name, never over another file. With a name no command to copy could carry, the sentence
    alone. Nothing for a rescue already in rulings/."""
    if in_rulings(rescued):
        return []
    if _unprintable(str(rescued)):
        return [MOVE_INTO_RULINGS]
    return [MOVE_INTO_RULINGS, f"Move it with: mv -n {shlex.quote(str(rescued))} rulings/"]


def _rescue_reminder(path: Path, sheet: dict[str, Any]) -> list[str]:
    """The reminder to move the ruling file in `path` into rulings/, when it is a rescue (it
    keeps the place it was rescued from, and the .rescued part of its name) outside rulings/."""
    if rescued_from(sheet, path) is None:
        return []
    return _move_into_rulings(path)


def _same_judge(existing: dict[str, Any], wanted: dict[str, Any]) -> bool:
    """Whether a ruling file judged the sitting a new one would, by the same judge: the same
    model at the same effort, under the same rubric and the same instructions."""
    try:
        return (
            existing["sitting"] == wanted["sitting"]
            and existing["judge"]["model"] == wanted["judge"]["model"]
            and existing["judge"]["effort"] == wanted["judge"]["effort"]
            and existing["rubric_sha256"] == wanted["rubric_sha256"]
            and existing["instructions_sha256"] == wanted["instructions_sha256"]
        )
    except (KeyError, TypeError):
        return False


def _same_judging(existing: dict[str, Any], wanted: dict[str, Any]) -> bool:
    """Whether a ruling file is a copy of the judging in `wanted`: by the same judge, begun at
    the same time with the same seed."""
    try:
        return (
            _same_judge(existing, wanted)
            and existing["judged"] == wanted["judged"]
            and existing["seed"] == wanted["seed"]
        )
    except (KeyError, TypeError):
        return False


def ruling_files_here(*also: Path) -> list[tuple[Path, dict[str, Any]]]:
    """The ruling files directly in rulings/ and in the current folder, and any of `also` that
    is there, each once, by name: the places a judging's files are kept, or rescued to. A
    file that cannot be read as a ruling file holding a list of rulings is left out."""
    found: dict[str, tuple[Path, dict[str, Any]]] = {}
    candidates = [*Path("rulings").glob("*.json"), *Path(".").glob("*.json"), *also]
    for candidate in sorted(candidates, key=lambda name: (len(str(name)), str(name))):
        try:
            where = os.path.realpath(candidate)
            there = ruling.load(candidate)
            wanted = (
                isinstance(there, dict)
                and there.get("format") == ruling.FORMAT
                and isinstance(there.get("rulings"), list)
            )
        except (OSError, ValueError):
            continue
        if wanted:
            found.setdefault(where, (candidate, there))
    return sorted(found.values(), key=lambda pair: str(pair[0]))


def _command(label: str, command: str, *paths: str | Path) -> str | None:
    """A labelled command to copy, or None when a path in it holds a character that could not
    be printed in one."""
    if any(_unprintable(str(path)) for path in paths):
        return None
    return f"{label} {command}"


NO_COMMAND = (
    "Its path holds a control character or is not UTF-8, so no command for it can be "
    "printed. Rename it first."
)


def _already_judged(
    found: list[tuple[Path, dict[str, Any]]], record_path: str, wanted: dict[str, Any]
) -> str:
    """Why not to begin a new judging: ruling files of the sitting by the same judge are kept
    here (`found`). The first of their judgings is the one the tally counts. When it is
    unfinished and judged the record given, the copy of it that holds the most rulings is to
    be carried on, with the command; otherwise it says why the new judging would never count,
    and why the first cannot be carried on, with no command that would itself be refused."""
    first = min(found, key=lambda pair: (pair[1].get("judged", ""), str(pair[0])))[1]
    copies = [pair for pair in found if _same_judging(pair[1], first)]
    where, sheet = max(copies, key=lambda pair: (len(pair[1]["rulings"]), -found.index(pair)))
    settings, held = wanted["judge"], len(sheet["rulings"])
    said = (
        f"{printer.path(where)} holds a judging of this sitting by the same judge, "
        f"{settings['model']} at effort {settings['effort']}, under the same rubric and "
        f"instructions: {held} of {ruling.RULINGS} rulings. cbc tally counts only the first "
        "judging of a sitting, so a new judging by this judge would be paid for and never "
        "counted."
    )
    try:
        given_bytes: bytes | None = Path(record_path).read_bytes()
    except (OSError, ValueError):
        given_bytes = None
    given = None if given_bytes is None else judge.sha256(given_bytes)
    same_record = given == sheet["record"].get("sha256")
    lines = [said]
    refused = None
    if held < ruling.RULINGS and same_record:
        refused = _carry_on_refusal(where, sheet, given_bytes, wanted)
    if refused is not None:
        lines.append("It cannot be carried on.")
        lines.append(refused)
        lines.append(ANOTHER_JUDGE)
    elif held < ruling.RULINGS and same_record:
        record_arg = None if _named_record(sheet).record_bytes is not None else record_path
        command = _command(
            "Carry on with:",
            ruling.carry_on_command(where, record_arg),
            where,
            *([] if record_arg is None else [record_arg]),
        )
        lines.append("Carry it on instead.")
        lines.append(command or NO_COMMAND)
    else:
        if held == ruling.RULINGS:
            lines.append("It is finished.")
            printed = _command("Print it with:", _print_command(where), where)
            if printed:
                lines.append(printed)
        else:
            lines.append(
                "It cannot be carried on from this record: the record given is not the one it "
                "judged (its SHA-256 differs), as when the record has been saved again with "
                "other bytes. Restore the record as it was judged (from git, say), then carry "
                "the file on with cbc judge --resume."
            )
        lines.append(ANOTHER_JUDGE)
    lines += _rescue_reminder(where, sheet)
    return "\n".join(lines)


ANOTHER_JUDGE = (
    "Another model (--model) may still judge the sitting, or another effort (--effort, with "
    "--out naming a new .json file in rulings/): the tally lists those rulings under their own "
    "judge."
)


def _carry_on_refusal(
    path: Path, sheet: dict[str, Any], record_bytes: bytes | None, wanted: dict[str, Any]
) -> str | None:
    """Why the unfinished ruling file in `path`, on the record given (`record_bytes`, the one
    it judged), cannot be carried on for the new judging in `wanted`: --resume would refuse
    it, as it does not hold, was begun by a judge of another provenance, or under another
    rubric or other instructions; or it was begun by another judge, whose settings carrying it
    on would keep. None when it can be carried on."""
    found = ruling.faults(sheet, record_bytes)
    if found:
        return _faults_message(path, found)
    if not _writable(sheet):
        return _faults_message(path, [NOT_UTF8])
    if sheet["provenance"] != wanted["provenance"]:
        return (
            f"This ruling file is {sheet['provenance']}, and a {wanted['provenance']} judge "
            "cannot add to it."
        )
    if sheet["rubric_sha256"] != wanted["rubric_sha256"]:
        return "It was begun under another rubric."
    if sheet["instructions_sha256"] != wanted["instructions_sha256"]:
        return "It was begun with other instructions for the judge."
    settings = sheet["judge"]
    if (settings["model"], settings["effort"]) != (
        wanted["judge"]["model"],
        wanted["judge"]["effort"],
    ):
        return (
            f"It was begun by another judge, {settings['model']} at effort "
            f"{settings['effort']}, which would make the rulings still to come."
        )
    return None


def _copy_ahead(path: Path, sheet: dict[str, Any], record_arg: str | None) -> str | None:
    """Why not to carry on the unfinished ruling file in `path`: another copy of the same
    judging, in rulings/ or in the current folder, holds more rulings, which carrying this
    file on would pay for again. The copy holding the most, with the command for it; None
    when no copy holds more."""
    held = len(sheet["rulings"])
    ahead = [
        (where, there)
        for where, there in ruling_files_here()
        if _same_judging(there, sheet)
        and not _same_file(where, path)
        and len(there["rulings"]) > held
    ]
    if not ahead:
        return None
    where, there = max(ahead, key=lambda pair: (len(pair[1]["rulings"]), -ahead.index(pair)))
    made = len(there["rulings"])
    lines = [
        f"Another copy of this judging holds {made} of {ruling.RULINGS} rulings, more than the "
        f"{held} in {printer.path(path)}. Carrying that file on would pay for them again. The "
        f"copy is {printer.path(where)}."
    ]
    if made < ruling.RULINGS:
        lines.append("Carry that copy on instead.")
        command = ruling.carry_on_command(where, record_arg)
        extra = [] if record_arg is None else [record_arg]
        lines.append(_command("Carry on with:", command, where, *extra) or NO_COMMAND)
    else:
        lines.append("That copy is finished.")
        printed = _command("Print it with:", _print_command(where), where)
        if printed:
            lines.append(printed)
    lines += _rescue_reminder(where, there)
    return "\n".join(lines)


def _earlier_on_disk(path: Path, sheet: dict[str, Any]) -> Path | None:
    """`path`, when the ruling file there holds an earlier judging of the sitting in `sheet`
    by the same judge: one begun strictly before it."""
    try:
        there = ruling.load(path)
    except (OSError, ValueError):
        return None
    if isinstance(there, dict) and _same_judge(there, sheet) and _begun_before(there, sheet):
        return path
    return None


def _begun_before(one: dict[str, Any], other: dict[str, Any]) -> bool:
    judged = one.get("judged")
    return isinstance(judged, str) and judged < other["judged"]


def _later_judging(path: Path, sheet: dict[str, Any], record_arg: str | None) -> str | None:
    """Why not to carry on the unfinished ruling file in `path`: rulings/ or the current
    folder holds an earlier judging of its sitting by the same judge, begun strictly before
    it. cbc tally counts only the first judging of a sitting, so carrying this one on would be
    paid for and never counted. The earlier judging's fullest copy, with the command to print
    it or carry it on; None when there is no earlier judging."""
    found = [
        (where, there)
        for where, there in ruling_files_here()
        if _same_judge(there, sheet) and not _same_file(where, path) and _begun_before(there, sheet)
    ]
    if not found:
        return None
    first = min(found, key=lambda pair: (pair[1]["judged"], str(pair[0])))[1]
    copies = [pair for pair in found if _same_judging(pair[1], first)]
    where, there = max(copies, key=lambda pair: (len(pair[1]["rulings"]), -found.index(pair)))
    held = len(there["rulings"])
    lines = [
        f"{printer.path(path)} holds a later judging than one kept here: cbc tally counts "
        "only the first judging of a sitting, so carrying this file on would be paid for and "
        f"never counted. The earlier judging, by the same judge, holds {held} of "
        f"{ruling.RULINGS} rulings in {printer.path(where)}."
    ]
    if held < ruling.RULINGS:
        lines.append("Carry that judging on instead.")
        record = None if _named_record(there).record_bytes is not None else record_arg
        command = ruling.carry_on_command(where, record)
        extra = [] if record is None else [record]
        lines.append(_command("Carry on with:", command, where, *extra) or NO_COMMAND)
    else:
        lines.append("It is finished.")
        printed = _command("Print it with:", _print_command(where), where)
        if printed:
            lines.append(printed)
    lines += _rescue_reminder(where, there)
    return "\n".join(lines)


def _sent(sheet: dict[str, Any], in_flight: list[dict[str, Any]]) -> int:
    return ruling.requests_sent(sheet) + len(in_flight)


def _spent_line(sheet: dict[str, Any], in_flight: list[dict[str, Any]]) -> str:
    """What judging has spent, the rulings made and the requests of one under way included."""
    spent, unpriced = ruling.cost(sheet)
    requested = sheet["judge"]["model"]
    for entry in in_flight:
        price, missing = request_cost(entry, requested)
        spent, unpriced = spent + price, unpriced + missing
    words = ruling.spend_words(
        spent, unpriced, _sent(sheet, in_flight), whole=" that came back whole", on="on"
    )
    return f"Spent so far: {words}."


def _rescue(sheet: dict[str, Any], path: Path, out: TextIO) -> Path | None:
    """Write a ruling file that could not be saved where it belongs to a rescue file in the
    current folder, never over another file, under a name free in rulings/ too, where it is
    to be moved. If that fails too, print it between two marker lines. Returns the rescue
    file, or None when the file was printed.

    The printed file is JSON to be saved as it is, not a message, so its lines are not wrapped.
    """
    # The rescue keeps the place it was rescued from: the file it was rescued from, or, for a
    # rescue of a rescue, the place the first rescue kept. It tells a rescue from a file a user
    # named as one.
    origin = rescued_from(sheet, path)
    if origin is None:  # a ruling file is committed, so it never keeps an absolute path
        origin = Path(record_name(str(path))) if path.is_absolute() else path
    kept = sheet | {"rescued_from": str(origin)}
    text = json.dumps(kept, indent=2, ensure_ascii=False) + "\n"
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:  # text UTF-8 cannot hold is written as JSON escapes instead
        text = json.dumps(kept, indent=2) + "\n"
    failure: OSError | ValueError | None = None
    for name in _rescue_names(path):
        try:
            file = open(name, "x", encoding="utf-8", newline="\n")
        except FileExistsError:
            continue
        except (OSError, ValueError) as error:
            failure = error
            break
        try:
            with file:
                file.write(text)
        except (OSError, ValueError) as error:
            failure = error
            with contextlib.suppress(OSError):
                name.unlink()  # half a file would not hold
            break
        return name
    why = f" ({_why(failure)})" if failure is not None else ""
    said = (
        f"No rescue file could be written in this folder either{why}. The ruling file "
        "follows, between two marker lines."
    )
    print(_fill(said), file=out)
    print(RESCUE_BEGINS, file=out)
    print(text, end="", file=out)
    print(RESCUE_ENDS, file=out)
    return None


def _rescue_names(path: Path) -> Iterator[Path]:
    """The names a rescue of the ruling file in `path` may take, in the current folder, in
    order: <stem>.rescued.json, then .rescued-2.json and on, leaving out any name taken in
    rulings/, where the rescue is to be moved under its own name, over nothing."""
    stem = belongs(path).name.removesuffix(".json")
    for number in range(1, 1000):
        name = Path(f"{stem}.rescued.json" if number == 1 else f"{stem}.rescued-{number}.json")
        if not os.path.lexists(Path("rulings") / name):
            yield name


def _free_rescue_name(path: Path) -> Path:
    """The first rescue name for `path` that is free here and in rulings/: the name to save
    a printed rescue under."""
    for name in _rescue_names(path):
        if not os.path.lexists(name):
            return name
    return Path(f"{belongs(path).name.removesuffix('.json')}.rescued.json")


def _why(error: Exception) -> str:
    """Why a file could not be written, in plain words."""
    if isinstance(error, UnicodeEncodeError):
        return "it holds text that cannot be written as UTF-8"
    return str(getattr(error, "strerror", None) or error)


def _message(text: str) -> str:
    """A message wrapped line by line at printer.WIDTH: prose filled, an indented line (a fault
    in a list) with a hanging indent of four, and a command to copy left whole on its line."""
    lines = []
    for line in text.split("\n"):
        if line.startswith(COMMAND_LABELS):
            lines.append(line)
        elif line.startswith("  "):
            lines.append(printer.naming(line.strip(), "  ", "    ", alone="    "))
        else:
            lines.append(_fill(line))
    return "\n".join(lines)


def _fill(text: str) -> str:
    """Wrap a line at the terminal's width, but never break a file name: a file's path marked
    with printer.path goes on a line of its own when it cannot share one."""
    return printer.naming(text)


def _frozen_rubric() -> str:
    """The rubric, when it and the judge's instructions are the frozen ones. Raises
    ValueError otherwise."""
    rubric = judge.rubric_text()
    if judge.sha256(rubric) != judge.FROZEN["src/cbc/rubric.md"]:
        raise ValueError(
            "The rubric has changed since it was frozen, so no ruling can be made by it."
        )
    if judge.instructions_sha256() != judge.FROZEN[judge.INSTRUCTIONS]:
        raise ValueError(
            "The judge's instructions have changed since they were frozen, so no ruling can "
            "be made with them."
        )
    return rubric


def _judgeable(record: dict[str, Any], settings: dict[str, Any], record_path: str) -> None:
    """Refuse a record the judge cannot seat, an unfinished sitting, or a judge that spoke,
    or one that may fall back to a model that spoke. `record_path` is where the record was
    read from, named in the command that finishes an unfinished sitting."""
    judge.seat_names(record)
    why = judge.unfinished(record, record_path)
    if why:
        raise ValueError(why)
    if settings["let_a_speaker_judge"]:
        return
    model, spoke = settings["model"], judge.speakers(record)
    if model in spoke:
        raise ValueError(
            f"{model} spoke in this sitting, so it would judge its own words. Choose another "
            "judge with --model, or allow it with --let-a-speaker-judge."
        )
    if settings["fallbacks"] and model in MODELS_WITH_FALLBACK:
        targets = [target for target in FALLBACK_TARGETS.get(model, ()) if target in spoke]
        if targets:
            raise ValueError(
                f"With --fallbacks, {model} may fall back to {targets[0]}, which spoke in this "
                "sitting, so a ruling could be made on its own words. Leave out --fallbacks, "
                "choose another judge with --model, or allow it with --let-a-speaker-judge."
            )


def _nameable(name: str) -> None:
    """Refuse, before any request, a record whose name a ruling file could not keep: one
    holding a control character, which a ruling file is refused for, or bytes that are not
    UTF-8, which Python holds as lone surrogates and no ruling file can be saved with."""
    if any(unicodedata.category(letter) == "Cc" for letter in name):
        raise ValueError(
            "The record's file name holds a control character, so a ruling on it could not be "
            "read back. Rename the record, then judge it."
        )
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(
            "The record's file name is not valid UTF-8, so no ruling on it could be saved. "
            "Rename the record, then judge it."
        ) from error


_unprintable = printer.unprintable


def _printable_out(name: str) -> None:
    """Refuse, before any request, a name given with --out that a command to copy could not
    carry."""
    why = _unprintable(name)
    if why:
        raise ValueError(
            f"The ruling file's name given with --out {why}, so it could not be printed in a "
            "command to copy. Name another file with --out."
        )


def _printable_path(name: str, given: str, then: str) -> None:
    """Refuse, before any request, a path a command to copy could not carry: the whole path,
    its folders included, not only its file name."""
    why = _unprintable(name)
    if why:
        raise ValueError(
            f"The path given {given} {why}, so it could not be printed in a command to copy. {then}"
        )


def _fresh_ruling(
    args: argparse.Namespace, provenance: str, now: datetime | None
) -> tuple[dict[str, Any], Path, dict[str, Any], str | None]:
    """A new ruling file, where it will be saved, its record, and the record's path to name
    in a command that carries it on (None when the file's own name for it is found from here).
    Raises ValueError in plain words."""
    if not args.path:
        raise ValueError(
            "Name the record to judge: cbc judge RECORD. Carry an unfinished ruling on with "
            "--resume RULING_FILE."
        )
    if args.record is not None:
        raise ValueError(
            "--record goes with --resume. To judge a record, name it: cbc judge RECORD."
        )
    if args.out == "":
        raise ValueError("--out names no file. Leave it out, or name the ruling file.")
    if args.out is not None:
        _printable_out(args.out)
    if args.model == "":
        raise ValueError("--model names no model. Leave it out, or name the judge's model.")
    record_bytes = Path(args.path).read_bytes()
    record = _load_checked(args.path)
    rubric = _frozen_rubric()
    if provenance == "live" and record["provenance"] != "live":
        raise ValueError("This record was made by a stand-in. The judge rules on live sittings.")
    if (
        provenance == "live"
        and args.out is not None
        and not (
            _same_file(Path(args.out).parent, "rulings")
            and Path(args.out).name.endswith(".json")
            and not Path(args.out).name.startswith(".")
        )
    ):
        # The plan keeps every ruling file made on a live record in rulings/, where the tally
        # reads them all, and moves none there but a rescue. The shell's rulings/*.json passes
        # over a name that begins with a dot, and every name that does not end in .json.
        raise ValueError(
            "A ruling file on a live record is kept in rulings/, where cbc tally "
            "rulings/*.json reads every one, so --out must name a .json file directly in "
            "rulings/, with a name that does not begin with a dot. Leave --out out to save it "
            "there under its default name."
        )
    settings = {
        "model": args.model or judge.DEFAULT_JUDGE,
        "effort": args.effort or judge.DEFAULT_JUDGE_EFFORT,
        "max_tokens": (
            judge.DEFAULT_JUDGE_MAX_TOKENS if args.max_tokens is None else args.max_tokens
        ),
        "fallbacks": args.fallbacks,
        "let_a_speaker_judge": args.let_a_speaker_judge,
    }
    judge.check_settings(settings)
    _judgeable(record, settings, args.path)
    if not isinstance(record.get("started"), str):
        raise ValueError(
            "The record gives no start time, so its sitting cannot be named. It cannot be judged."
        )
    _nameable(record_name(args.path))
    _printable_path(args.path, "for the record", "Move or rename the record, then judge it.")
    judged = (datetime.now(UTC) if now is None else now).strftime("%Y-%m-%dT%H:%M:%SZ")
    sheet = ruling.new_ruling_file(
        record=record,
        record_name=record_name(args.path),
        record_bytes=record_bytes,
        settings=settings,
        seed=judge.seed_of(record_bytes) if args.seed is None else args.seed,
        seed_source="record" if args.seed is None else "given",
        provenance=provenance,
        judged=judged,
        rubric=rubric,
    )
    record_arg = None if _named_record(sheet)[0] is not None else args.path
    path = _ruling_out(args.out, args.path, sheet)
    return sheet, path, record, record_arg


def _ruling_out(out: str | None, record_path: str, wanted: dict[str, Any]) -> Path:
    """Where a new ruling will be saved, checked by writing a probe file in its folder.

    The probe has a name of its own, made by tempfile, and is removed at once. Each save
    writes its draft under a name of its own too (see ruling.save), so a draft left over from
    a run that was stopped never blocks a new one. A name too long for the folder is refused.
    `record_path` is the record given, named in a command that carries an existing file on
    when it is that file's record, and `wanted` is the new ruling file. Raises ValueError.
    """
    path = _new_file(out, ruling_path(record_path, wanted["judge"]["model"]), "ruling")
    found = [
        pair
        for pair in ruling_files_here(*([path] if path.exists() else []))
        if _same_judge(pair[1], wanted)
    ]
    if found:
        raise ValueError(_already_judged(found, record_path, wanted))
    if path.exists():
        raise ValueError(_existing(path, record_path, wanted))
    _probe(path, "ruling")
    return path


def _new_file(out: str | None, default: Path, what: str) -> Path:
    """The file that --out names, or the default. Raises ValueError if it names a folder, or if
    the name is too long for its folder. `what` is what the file holds, for the message."""
    if out is not None and out.endswith(("/", os.sep)):
        raise ValueError(f"--out names a file, not a folder: {printer.path(out)}")
    path = Path(out) if out else default
    try:
        longest = os.pathconf(path.parent if path.parent.is_dir() else ".", "PC_NAME_MAX")
    except (AttributeError, OSError, ValueError):  # not known here: save() will tell
        longest = None
    if longest is not None and len(os.fsencode(path.name)) > longest:
        raise ValueError(
            f"The {what} file's name is too long for this folder. Name a shorter file with --out."
        )
    if path.is_dir():
        raise ValueError(f"--out names a file, not a folder: {printer.path(path)}")
    return path


def _probe(path: Path, what: str) -> None:
    """Write a probe file in a file's folder, so that nothing is paid for that could not then
    be saved. Raises ValueError with plain words."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cbc-", suffix=".probe"):
            pass
    except OSError as error:
        raise ValueError(
            f"The {what} cannot be written to {printer.path(path)}: {error.strerror or error}."
        ) from error


def _existing(path: Path, record_path: str, wanted: dict[str, Any]) -> str:
    """What to do about a ruling file that is already where a new one would be saved, when it
    is no judging of this sitting by the same judge (those are handled by _already_judged).

    A finished file is printed. An unfinished file may be carried on only when the record
    given is the one it judged, by SHA-256. The command to carry it on then names no --record
    when the name the file keeps for its record leads to it from here, and names the record
    given otherwise. When the record given is not the one it judged, it says so plainly, with
    no command: either the record at that path has changed, or the file judged another
    record, which it names.
    """
    exists = f"{printer.path(path)} already exists."
    try:
        existing = ruling.load(path)
        finished = not ruling.is_unfinished(existing)
        named = _named_record(existing)
        judged_sha = existing["record"]["sha256"]
        judged_name = existing["record"]["file"]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return f"{exists} Name another file with --out."
    if finished:
        return f"{exists} Name another file with --out.\nPrint it with: {_print_command(path)}"
    try:
        given_bytes: bytes | None = Path(record_path).read_bytes()
    except (OSError, ValueError):
        given_bytes = None
    given = None if given_bytes is None else judge.sha256(given_bytes)
    if given != judged_sha:
        if named.record_file is not None and _same_file(named.record_file, record_path):
            return (
                f"{exists} It is an unfinished ruling on {printer.path(record_path)}, but that "
                "record has changed since it was judged (its SHA-256 differs). Name another "
                "file with --out."
            )
        return (
            f"{exists} It is an unfinished ruling on another record, "
            f"{printer.path(judged_name)}, not on {printer.path(record_path)}. Name another "
            "file with --out."
        )
    refused = _carry_on_refusal(path, existing, given_bytes, wanted)
    if refused is not None:
        return (
            f"{exists} It cannot be carried on by this judge, so name another file with "
            f"--out.\n{refused}"
        )
    record_arg = None if named.record_bytes is not None else record_path
    command = ruling.carry_on_command(path, record_arg)
    return (
        f"{exists} Name another file with --out, or carry the unfinished ruling on.\n"
        f"Carry on with: {command}"
    )


def _same_file(one: str | Path, other: str | Path) -> bool:
    """Whether two names lead to the same place from here."""
    try:
        return Path(one).resolve() == Path(other).resolve()
    except (OSError, ValueError, RuntimeError):
        return False


def record_name(path: str) -> str:
    """The record's path as a ruling file keeps it: from the current folder when it is under
    it, else its file name alone. A ruling file never holds an absolute path."""
    where = Path(path).resolve()
    try:
        return where.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return where.name


def _ruling_to_resume(
    args: argparse.Namespace, provenance: str
) -> tuple[dict[str, Any], Path, dict[str, Any], str | None]:
    """An unfinished ruling file, checked, where it is, its record, and the record's path to
    name in a command that carries it on. Raises ValueError in plain words."""
    given = {
        "the record": args.path is not None,
        "--model": args.model is not None,
        "--effort": args.effort is not None,
        "--seed": args.seed is not None,
        "--out": args.out is not None,
        "--max-tokens": args.max_tokens is not None,
        "--fallbacks": args.fallbacks,
        "--let-a-speaker-judge": args.let_a_speaker_judge,
    }
    if any(given.values()):
        raise ValueError(RESUME_KEEPS_ITS_RULING)
    if args.resume == "":
        raise ValueError("--resume names no ruling file. Name the ruling file to carry on.")
    if args.record == "":
        raise ValueError(
            "--record names no file. Leave it out, or name the record that was judged."
        )
    _printable_path(args.resume, "with --resume", "Move or rename it, then carry it on.")
    if args.record is not None:
        _printable_path(
            args.record, "with --record", "Move or rename the record, then name it again."
        )
    path = Path(args.resume)
    try:
        sheet = ruling.load(path)
    except (OSError, ValueError) as error:
        why = error.strerror or error if isinstance(error, OSError) else error
        said = f"Could not read a ruling from {printer.path(path)}: {why}."
        moved = Path("rulings") / path.name
        if isinstance(error, FileNotFoundError) and not in_rulings(path) and moved.is_file():
            # A rescue moved into rulings/ before it was carried on, as the screen allows.
            said += "\n" + _found_in_rulings(moved, args.record)
        raise ValueError(said) from error
    _holds(sheet, None, path)
    if not _writable(sheet):
        raise ValueError(_faults_message(path, [NOT_UTF8]))
    if not ruling.is_unfinished(sheet):
        said = (
            f"{printer.path(path)} already holds all {ruling.RULINGS} rulings.\n"
            f"Print it with: {_print_command(path)}"
        )
        reminder = _rescue_reminder(path, sheet)
        if reminder:
            said += "\n" + "\n".join(reminder)
        raise ValueError(said)
    record_arg = None if _named_record(sheet)[0] is not None else args.record
    ahead = _copy_ahead(path, sheet, record_arg) or _later_judging(path, sheet, record_arg)
    if ahead:
        raise ValueError(ahead)
    if sheet["provenance"] != provenance:
        raise ValueError(
            f"This ruling file is {sheet['provenance']}, and a {provenance} judge cannot add to it."
        )
    stored = sheet["record"]["file"]
    record_file = Path(stored if args.record is None else args.record)
    try:
        record_bytes = record_file.read_bytes()
    except (OSError, ValueError) as error:
        if args.record is not None:
            why = error.strerror or error if isinstance(error, OSError) else error
            said = f"Could not read a record from {printer.path(args.record)}: {why}."
            raise ValueError(said) from error
        if _named_record(sheet).state == "unreadable":
            raise ValueError(
                f"The record this ruling was made from, {printer.path(stored)}, is there but "
                f"could not be read: {_why(error)}. Name the record with --record."
            ) from error
        raise ValueError(
            f"The record this ruling was made from, {printer.path(stored)}, was not found from "
            f"this folder. Run it from the folder that holds {printer.path(stored)}, or name "
            "the record with --record."
        ) from error
    if judge.sha256(record_bytes) != sheet["record"]["sha256"]:
        raise ValueError(
            f"{printer.path(record_file)} is not the record that was judged (its SHA-256 "
            "differs), so the ruling cannot be carried on."
        )
    record = _load_checked(str(record_file))
    _holds(sheet, record_bytes, path)
    if judge.sha256(_frozen_rubric()) != sheet["rubric_sha256"]:
        raise ValueError(
            "This ruling was begun under another rubric, so it cannot be carried on under this one."
        )
    if sheet["instructions_sha256"] != judge.instructions_sha256():
        raise ValueError(
            "This ruling was begun with other instructions for the judge, so it cannot be "
            "carried on with these."
        )
    _judgeable(record, sheet["judge"], str(record_file))
    record_arg = None if _named_record(sheet)[0] is not None else args.record
    return sheet, path, record, record_arg


def _holds(sheet: Any, record_bytes: bytes | None, path: Path) -> None:
    found = ruling.faults(sheet, record_bytes)
    if found:
        raise ValueError(_faults_message(path, found))


def _faults_message(path: str | Path, found: list[str]) -> str:
    listed = "\n".join(f"  {fault}" for fault in found)
    return f"The ruling in {printer.path(path)} does not hold:\n{listed}"


def ruling_path(record_path: str, model: str) -> Path:
    """Where a ruling is saved unless --out says otherwise: named by its record and judge."""
    return Path("rulings") / f"{Path(record_path).stem}.{model}.json"


def _attempt_cost(model: str, reads: int, room: int) -> float:
    """The most one attempt can cost: what it reads, priced as a cache write, and its room."""
    price = PRICES[model]
    return (reads * max(price.input, price.cache_write) + room * price.output) / 1_000_000


def judge_worst(
    record: dict[str, Any], keys: list[dict[str, str]], settings: dict[str, Any], rubric: str
) -> float | None:
    """The most the rulings under `keys` can cost, as judge_ceiling estimates it, or None when
    the judge, or a model it may fall back to, has no listed price."""
    model = settings["model"]
    targets: tuple[str, ...] = ()
    if settings["fallbacks"] and model in MODELS_WITH_FALLBACK:
        targets = FALLBACK_TARGETS.get(model, ())
        if not targets:
            return None
    if any(name not in PRICES for name in (model, *targets)):
        return None
    room = settings["max_tokens"]
    form = len(json.dumps(judge.schema()))
    worst = 0.0
    for key in keys:
        words, _ = judge.transcript(record, key)
        reads = (len(rubric) + form + len(words) + 200) // 3
        for tokens in (room, judge.retry_tokens(room)):
            worst += _attempt_cost(model, reads, tokens)
            if targets:
                worst += max(_attempt_cost(target, reads, tokens) for target in targets)
    return worst


def judge_ceiling(
    record: dict[str, Any],
    keys: list[dict[str, str]],
    settings: dict[str, Any],
    rubric: str,
    max_cost: float,
    spent: float = 0.0,
) -> str:
    """What the rulings still to come can cost at most, printed before the first request.
    `spent` is what the ruling file carried on has spent already, as it keeps it.

    The judge reads the rubric, the form and the transcript: their characters divided by
    three, priced at the dearer of reading and writing the cache. That is an estimate, not a
    bound: the requests of the first sittings ran about two characters to a token, so what
    the judge reads can cost more than is counted here. Each ruling may be asked twice, the
    second time with more room after a reply cut off at max_tokens. With fallbacks on, each
    request is counted twice: a declined attempt on the judge and an attempt on the dearest
    model it may fall back to.
    """
    model = settings["model"]
    targets = ()
    if settings["fallbacks"] and model in MODELS_WITH_FALLBACK:
        targets = FALLBACK_TARGETS.get(model, ())
    unpriced = [name for name in (model, *targets) if name not in PRICES]
    if model in unpriced:
        return textwrap.fill(
            f"There is no listed price for {model}, so no cost can be estimated and "
            "--max-cost cannot stop this judging once it has begun (--max-cost 0 sends "
            "nothing).",
            printer.WIDTH,
            break_on_hyphens=False,
        )
    if unpriced or (settings["fallbacks"] and model in MODELS_WITH_FALLBACK and not targets):
        return _fill(
            f"{model} may fall back to a model with no listed price here, so no ceiling can be "
            "given for judging with --fallbacks."
        )
    room = settings["max_tokens"]
    rooms = (room, judge.retry_tokens(room))
    worst = judge_worst(record, keys, settings, rubric) or 0.0
    rulings = printer.counted(len(keys), "ruling")
    lines = [
        f"{rulings} to come, on {model}, effort {settings['effort']}. "
        f"Each may be asked twice if its answer does not fit the form. An answer may run to "
        f"{room:,} tokens, thinking included, and a retry after one cut off there to "
        f"{rooms[1]:,}.",
    ]
    if targets:
        dearest = max(targets, key=lambda target: _attempt_cost(target, 1, 1))
        lines.append(
            f"Fallbacks are on, so each request is counted as a declined attempt on {model} "
            f"and an attempt on {dearest}, the dearest model it may fall back to."
        )
    to_come = "the ruling to come" if len(keys) == 1 else "the rulings to come"
    lines.append(f"At most about {dollars(worst)} for {to_come}.")
    if spent:
        lines.append(
            f"Spent on this ruling file before: about {dollars(spent)}, which counts against "
            "--max-cost."
        )
    lines += [
        f"Judging stops before any request, a retry included, once the estimated cost has "
        f"reached {dollars(max_cost)} (--max-cost), so it can pass that by one request at most.",
    ]
    return "\n".join(textwrap.fill(line, printer.WIDTH, break_on_hyphens=False) for line in lines)


def _ruling(path: str, out: TextIO, *, reasons: bool = False, record: str | None = None) -> int:
    try:
        sheet = ruling.load(path)
    except (OSError, ValueError) as error:  # ValueError: not JSON, or not text at all
        why = error.strerror or error if isinstance(error, OSError) else error
        said = f"Could not read a ruling from {printer.path(path)}: {why}."
        moved = Path("rulings") / Path(path).name
        if isinstance(error, FileNotFoundError) and not in_rulings(Path(path)) and moved.is_file():
            # A rescue moved into rulings/, as the screen says, is printed from there.
            said += (
                f"\nA file of that name is in rulings/{_as_a_rescue(moved)}. Print it from "
                f"there.\n{_command('Print it with:', _print_command(moved), moved) or NO_COMMAND}"
            )
        print(_message(said), file=out)
        return 1
    if record is not None:
        try:
            record_bytes = Path(record).read_bytes()
        except (OSError, ValueError) as error:
            why = error.strerror or error if isinstance(error, OSError) else error
            said = f"Could not read a record from {printer.path(record)}: {why}."
            print(_message(said), file=out)
            return 1
        note = None
    else:
        named = _named_record(sheet)
        record_bytes, note = named.record_bytes, named.note
    found = ruling.faults(sheet, record_bytes)
    if found:
        print(_message(_faults_message(path, found)), file=out)
        return 1
    # When the file's own name for its record is not found from here, a command to carry it on
    # must name the record: the one given, or a word to put in its place.
    record_path = None if _named_record(sheet)[0] is not None else (record or "RECORD")
    # cbc judge --resume refuses a file that another copy of its judging holds more than, or
    # that holds a later judging than one kept here: then no command to carry it on is given.
    refused = None
    if ruling.is_unfinished(sheet):
        here = Path(path)
        refused = _copy_ahead(here, sheet, record_path) or _later_judging(here, sheet, record_path)
    ruling.show(
        sheet, out, reasons=reasons, path=path, record_path=record_path, carry_on=refused is None
    )
    if note:
        print("\n" + _fill(note), file=out)
    if refused:
        print("\n" + _message(refused), file=out)
    return 0


class Named(NamedTuple):
    """The record a ruling file names, as found from the current folder.

    `record_bytes` is the record's bytes when they are the ones judged, else None. `state`
    says what was found: "checked", "absent", "differs" (another file at that path) or
    "unreadable" (a file there that could not be read). `found` holds the bytes read
    whatever their SHA-256. `note` says why the keys were not rebuilt, or is None.
    """

    record_bytes: bytes | None
    record_file: Path | None
    note: str | None
    state: str
    found: bytes | None = None


def _named_record(sheet: Any) -> Named:
    """The record a ruling file names, read from the current folder, or a note on why not."""
    named = sheet.get("record") if isinstance(sheet, dict) else None
    named = named.get("file") if isinstance(named, dict) else None
    unchecked = "so the keys, the seed and the hidden-name counts were not rebuilt"
    if not isinstance(named, str) or not named:
        note = f"The ruling names no record file, {unchecked}. Name it with --record."
        return Named(None, None, note, "absent")
    record_file = Path(named)
    where = printer.path(record_file)
    try:
        record_bytes = record_file.read_bytes()
    except (OSError, ValueError):  # ValueError: a name no file can have, such as one with a NUL
        try:
            there = record_file.exists() or record_file.is_symlink()
        except (OSError, ValueError):
            there = False
        if there:
            note = f"{where} could not be read, {unchecked} from it. Name the record with --record."
            return Named(None, record_file, note, "unreadable")
        note = f"{where} was not found, {unchecked} from it. Name the record with --record."
        return Named(None, record_file, note, "absent")
    expected = sheet["record"].get("sha256")
    if judge.sha256(record_bytes) != expected:
        note = (
            f"{where} is not the record that was judged (its SHA-256 differs), "
            f"{unchecked} from it. Name the record with --record."
        )
        return Named(None, record_file, note, "differs", record_bytes)
    return Named(record_bytes, record_file, None, "checked", record_bytes)


def _tally(paths: list[str], docket: str, judge_model: str, effort: str, out: TextIO) -> int:
    """Count what several ruling files show, as the judging plan reports it."""
    try:
        motions = _docket(docket, or_else=", or name it with --docket")
    except ValueError as error:
        print(_fill(str(error)), file=out)
        return 2
    entries = [_tally_entry(path) for path in _each_file_once(paths)]
    found = ruling.tally(entries, motions, judge_model, effort)
    for line in ruling.tally_lines(found):
        print(line, file=out)
    return 0 if found["counted"] else 1


def _docket(docket: str, *, or_else: str = "") -> list[str]:
    """The motions of the frozen docket. Raises ValueError, in plain words, for any other."""
    try:
        docket_bytes = Path(docket).read_bytes()
    except OSError as error:
        raise ValueError(
            f"The docket could not be read from {printer.path(docket)}: {_why(error)}. Run "
            f"this from the folder that holds docket/motions.md{or_else}."
        ) from error
    if judge.sha256(docket_bytes) != judge.FROZEN["docket/motions.md"]:
        raise ValueError(
            f"{printer.path(docket)} is not the frozen docket (its SHA-256 differs), so no "
            "sitting can be counted against it."
        )
    return ruling.docket_motions(docket_bytes.decode("utf-8"))


def _each_file_once(paths: list[str]) -> list[str]:
    """The names given, with a file named more than once, by any spelling, named once: by its
    shortest name, then the first in sorted order, so the order the names are given in does
    not matter."""
    names: dict[str, str] = {}
    for path in sorted(paths, key=lambda name: (len(name), name)):
        try:
            where = os.path.realpath(path)
        except (OSError, ValueError):
            where = path
        names.setdefault(where, path)
    return list(names.values())


def _tally_entry(path: str) -> dict[str, Any]:
    """One ruling file as the tally reads it, with the bytes of the record it names, read
    from the current folder whatever their SHA-256, so the tally can tell a record that is
    not here from one that is here but is not the one judged."""
    try:
        sheet = ruling.load(path)
    except (OSError, ValueError) as error:
        return {"name": path, "unread": str(getattr(error, "strerror", None) or error)}
    named = _named_record(sheet)
    return {
        "name": path,
        "unread": None,
        "sheet": sheet,
        "record_bytes": named.found,
        "record_state": named.state,
        "record_at": None if named.record_file is None else str(named.record_file),
    }


if __name__ == "__main__":
    raise SystemExit(main())
