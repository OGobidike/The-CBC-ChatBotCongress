"""The commands of the hosted chamber: `cbc hosted setup`, `cbc hosted count`, and how
`cbc debate --hosted` is held.

They are part of the command line in cli.py, which hands them on to here. How a hosted sitting
works is in hosted.py, and what its agents are is in agents.py; this module starts them,
says what happened, and counts.
"""

import argparse
import math
import shlex
from pathlib import Path
from typing import Any, TextIO

import anthropic
import httpx2
from dotenv import load_dotenv

from cbc import agents, chair, cli, hosted, printer
from cbc.chamber import DEFAULT_EFFORT, EFFORTS, ReplyLost
from cbc.pointers import at_another_speaker, numbers_left
from cbc.pricing import RUNNING_HOUR, dollars, estimate_cost, sitting_cost
from cbc.record import CHECKS, load, pins_of
from cbc.seats import load_personas

SITTINGS = "sittings"
DOCKET = "docket/motions.md"
LOCAL_FLAGS = (
    "A hosted sitting has one way to send the Chair's call and no fallback model. Leave out "
    "--chair and --no-fallbacks."
)
NO_PAST_RULING = (
    "The Book holds a past ruling on this question, and hosted speakers are never handed one. "
    "To hold the sitting without it, add --unseen."
)
WHOLE_CENTS = (
    "With a hosted sitting, --max-cost is the cap Anthropic holds: a whole number of cents, "
    "0.01 or more, such as 0.15."
)
CHAMBER_NO_KEY = cli.NO_KEY.replace("to hold a sitting", "for the hosted chamber")


def add_commands(commands: Any, help_format: Any) -> None:
    """Add `cbc hosted` and what it can do to the parser."""
    chamber = commands.add_parser(
        "hosted",
        formatter_class=help_format,
        help="set up and count sittings held on Claude Managed Agents",
        description=(
            "The hosted chamber: the speakers run as agents on Claude Managed Agents, a beta "
            "service, and the Chair and the record stay here. Set it up once with setup, then "
            'hold a sitting with: cbc debate --hosted "<motion>".'
        ),
    )
    does = chamber.add_subparsers(dest="hosted_command", required=True)
    setup = does.add_parser(
        "setup",
        formatter_class=help_format,
        help="make the agents a hosted sitting needs, in your own Claude account",
        description=(
            "Make what a hosted sitting needs in your Claude account: one environment that can "
            "reach no host, the three speakers, and the usher who calls them. Run again, it "
            "makes only what is missing and brings up to date what has changed. Nothing runs, so "
            "nothing is spent. An agent can be archived, and never deleted."
        ),
    )
    setup.add_argument(
        "--model",
        default=hosted.DEFAULT_MODEL,
        help="the Claude model that plays every speaker (default: %(default)s)",
    )
    setup.add_argument(
        "--effort",
        choices=EFFORTS,
        default=DEFAULT_EFFORT,
        help="how hard the speakers work (default: %(default)s)",
    )
    count = does.add_parser(
        "count",
        formatter_class=help_format,
        help="count what hosted sittings show, as the hosted plan reports it",
        description=(
            "Count what hosted sittings show, each by itself and all together: how many pointers "
            "were exact, relocated and unresolved, how many speeches were made with nobody asked "
            "twice, how often the usher added words of its own, and the cost as Anthropic counted "
            "it and as estimated from the tokens, beside the first local sitting in "
            f"{SITTINGS}/ on the same motion, by the same model at the same effort. A sitting "
            "counts if it is hosted, its motion is on the docket, and it is the first of those "
            "named on that motion, finished or not. Any other is listed apart with the reason. "
            "No API key, no network."
        ),
    )
    count.add_argument("paths", nargs="+", metavar="RECORD", help="the record files")


def run(args: argparse.Namespace, client: Any, out: TextIO) -> int:
    if args.hosted_command == "setup":
        return _setup(args, client, out)
    return _count(args.paths, out)


def _setup(args: argparse.Namespace, client: Any, out: TextIO) -> int:
    load_dotenv()

    def made() -> int:
        speaking = anthropic.Anthropic() if client is None else client
        _, news = agents.set_up(speaking, args.model, args.effort, load_personas())
        for said, names in (("Made", news.made), ("Brought up to date", news.changed)):
            if names:
                print(cli._fill(f"{said}: {', '.join(names)}."), file=out)
        if not news.made and not news.changed:
            print("Everything was in place already. Nothing was made or changed.", file=out)
        ready = (
            f"The hosted chamber is ready for speakers on {args.model} at {args.effort} effort. "
            "Nothing ran, so nothing was spent."
        )
        print(cli._fill(ready), file=out)
        return 0

    def cut_off(code: int) -> int:
        print("Run it again: it makes only what is missing.", file=out)
        return code

    return _with_claude(made, out, cut_off)


def _with_claude(work: Any, out: TextIO, then: Any) -> int:
    """Do some work with Claude, and say in plain words how it was cut off if it was. `then` is
    given the exit code of a cut, and says what is left and how to go on."""
    try:
        return work()
    except TypeError as error:
        # The SDK raises this before any request when it finds no key at all.
        if "authentication" not in str(error):
            raise
        print(f"\n{CHAMBER_NO_KEY}", file=out)
        return 2
    except anthropic.AuthenticationError as error:
        print(cli._refused_key(error, CHAMBER_NO_KEY), file=out)
        return 2
    except (anthropic.APIConnectionError, httpx2.RequestError, ReplyLost):
        print("\nThe connection to Claude was lost.", file=out)
    except anthropic.APIStatusError as error:
        said = f"Claude replied with an error: {cli._api_message(error)}"
        print("\n" + cli._fill(said), file=out)
    except KeyboardInterrupt:
        print("\nStopped.", file=out)
    return then(1)


# --- Holding a sitting ------------------------------------------------------------------------


def check_flags(args: argparse.Namespace) -> None:
    """Refuse what has no meaning on the hosted road. Raises ValueError in plain words."""
    if args.chair or args.no_fallbacks:
        raise ValueError(LOCAL_FLAGS)
    cents(args.max_cost)


def cents(max_cost: float | None) -> int | None:
    """A limit given in dollars, as the whole number of cents a cap is. Raises ValueError."""
    if max_cost is None:
        return None
    whole = round(max_cost * 100)
    if whole < 1 or abs(max_cost * 100 - whole) > 1e-6:
        raise ValueError(f"{WHOLE_CENTS} Got {max_cost:g}.")
    return whole


def new_part(args: argparse.Namespace, book: dict[str, Any] | None) -> dict[str, Any]:
    """The part "hosted" of a new record. Raises ValueError in plain words."""
    if book and book["handed"]:
        raise ValueError(NO_PAST_RULING)
    return hosted.new_part(cents(args.max_cost) or hosted.DEFAULT_CAP)


def hold(
    args: argparse.Namespace,
    client: Any,
    record: dict[str, Any],
    path: Path,
    personas: dict[str, str],
    provenance: str,
    out: TextIO,
) -> int:
    """Hold a hosted sitting whose record is ready, and say how it ended."""
    from cbc import shelf

    settings, part = record["settings"], record["hosted"]

    def held() -> int:
        cap = cents(args.max_cost)
        speaking = anthropic.Anthropic() if client is None else client
        company = None
        if part["session"] is None:
            company = agents.find(speaking, settings["model"], settings["effort"], personas)
        else:
            hosted.learn_cap(speaking, record, path)
        print(cli._message(_what_it_can_cost(record, cap)), file=out)
        for warning in shelf.before_it_spends(record):
            print(cli._fill(warning), file=out)
        print(file=out)
        finished = hosted.run_sitting(
            speaking,
            record,
            path,
            personas,
            out,
            provenance=provenance,
            company=company,
            cap=cap,
        )
        where = shlex.quote(str(path))
        if finished:
            said = f"\nThe record is in {printer.path(path)}.\nReplay it with: cbc replay {where}"
        else:
            said = (
                "Carry on with a higher limit: cbc debate --resume "
                f"{where} --max-cost {_enough(record) / 100:.2f}"
            )
        print(cli._message(said), file=out)
        return 0

    try:
        return _with_claude(held, out, lambda code: _cut_off(record, path, out))
    except agents.NotSetUp as missing:
        print(cli._message(_how_to_set_up(settings, missing)), file=out)
        return 2
    except hosted.NotMade as error:
        print("\n" + cli._fill(f"Stopped: {error}."), file=out)
        return _cut_off(record, path, out)
    except hosted.Ended as error:
        why = str(error)
        said = f"{why[:1].upper()}{why[1:]}, so this sitting cannot be carried on."
        print("\n" + cli._fill(said), file=out)
        return _cut_off(record, path, out, over=True)
    except ValueError as error:
        print(cli._message(f"This sitting cannot be held: {error}."), file=out)
        return 2


def _what_it_can_cost(record: dict[str, Any], cap: int | None) -> str:
    """Who holds the cap and how far it can be passed, printed before the first message."""
    to_come = len(chair.order()) - len(record["speeches"])
    limit = printer.counted(max(cap or 0, record["hosted"]["cap_cents"]), "cent")
    return (
        f"{printer.counted(to_come, 'speech', 'speeches')} to come, on "
        f"{record['settings']['model']}, held on Claude Managed Agents.\n"
        f"Anthropic holds the cap: {limit} for the whole sitting (--max-cost). It is checked "
        "before each request, so the sitting can pass it by the requests already running."
    )


def _how_to_set_up(settings: dict[str, Any], missing: Exception) -> str:
    return (
        f"The hosted chamber is not set up for speakers on {settings['model']} at "
        f"{settings['effort']} effort. Missing or out of date: {missing}. Nothing was made or "
        "spent.\n"
        f"Set it up with: cbc hosted setup --model {shlex.quote(settings['model'])} "
        f"--effort {settings['effort']}"
    )


def _enough(record: dict[str, Any]) -> int:
    """A cap, in cents, that should let the rest be held: what was spent, and half as much again
    as the speeches to come would cost at the price of those made. A guess, so never a small
    step: later speeches read more than earlier ones."""
    part, made = record["hosted"], len(record["speeches"])
    spent = max(part["cap_cents"], part["cost_cents"] or 0)
    if not made:
        return spent + hosted.DEFAULT_CAP
    to_come = len(chair.order()) - made
    return spent + max(5, math.ceil(1.5 * spent / made * to_come))


def _cut_off(record: dict[str, Any], path: Path, out: TextIO, *, over: bool = False) -> int:
    """Say what was kept of a hosted sitting that stopped, and how to carry it on."""
    if record["hosted"]["session"] is None:
        print("No session was opened, so no file was written.", file=out)
        return 1
    kept = (
        f"The record so far ({len(record['speeches'])} of {len(chair.order())} speeches) is kept "
        f"in {printer.path(path)}."
    )
    if not over:
        kept += (
            " Whatever was still running there ends by itself, under the cap. A speech made "
            "meanwhile is read from there when the sitting is carried on.\n"
            f"Carry on with: cbc debate --resume {shlex.quote(str(path))}"
        )
    print(cli._message(kept), file=out)
    return 1


# --- Counting ---------------------------------------------------------------------------------


def _count(paths: list[str], out: TextIO) -> int:
    """Count what hosted sittings show, as the hosted plan reports it."""
    try:
        motions = cli._docket(DOCKET)
    except ValueError as error:
        print(cli._message(str(error)), file=out)
        return 2
    counted, apart = _which_count(paths, motions)
    rows = [_row(name, record) for name, record in counted]
    for number, row in enumerate(rows, start=1):
        print(printer.naming(f"{number}. {row['motion']}", hang="   "), file=out)
        about = f"{printer.path(row['name'])}, {row['speakers']}"
        for line in (about, *_lines(row)):
            print(printer.naming(line, "   ", "     ", alone="     "), file=out)
        print(file=out)
    if len(rows) > 1:
        whole = _together(rows)
        print(f"All {len(rows)} sittings together:", file=out)
        for line in _lines(whole):
            print(printer.naming(line, "   ", "     "), file=out)
        print(file=out)
    if not rows:
        print("No sitting that counts was named.", file=out)
    if any(record["provenance"] == "stand-in" for _, record in counted):
        print(cli._fill(printer.STAND_IN_BANNER), file=out)
    if apart:
        print("In no count:", file=out)
        for name, why in apart:
            print(printer.naming(f"{printer.path(name)}: {why}", "  ", "    "), file=out)
    return 0 if rows else 1


def _which_count(
    paths: list[str], motions: list[str]
) -> tuple[list[tuple[str, dict[str, Any]]], list[tuple[str, str]]]:
    """The sittings that count, in the docket's order, and the others with their reasons."""
    found, apart = [], []
    for path in cli._each_file_once(paths):
        try:
            record = cli._load_checked(path)
        except ValueError as error:
            first, *_ = str(error).replace(printer.PATH, "").split("\n")
            apart.append((path, first))
            continue
        if "hosted" not in record:
            apart.append((path, "it was held on the local road"))
        elif record["motion"] not in motions:
            apart.append((path, "its motion is not on the docket"))
        else:
            found.append((path, record))
    counted: dict[str, tuple[str, dict[str, Any]]] = {}
    for path, record in sorted(found, key=lambda one: (one[1]["started"], one[0])):
        if record["motion"] in counted:
            apart.append((path, "an earlier sitting on its motion is counted"))
        else:
            counted[record["motion"]] = (path, record)
    return [counted[motion] for motion in motions if motion in counted], sorted(apart)


def _row(name: str, record: dict[str, Any]) -> dict[str, Any]:
    part, settings = record["hosted"], record["settings"]
    asked_twice = {entry["speech"] for entry in part["asked_again"]}
    local = _local_beside(record)
    if local is None:
        beside, spent = f"no local sitting like it is in {SITTINGS}/", None
    else:
        where, spent = local
        beside = f"the local sitting, {printer.path(where)}: about {dollars(spent)}"
    at_others, at_the_rest = _checks(record)
    speeches, of = record["speeches"], len(chair.order())
    made = sum(map(_made, speeches))
    return {
        "name": name,
        "motion": record["motion"],
        "speakers": f"{settings['model']} at {settings['effort']} effort",
        "at others": at_others,
        "at the rest": at_the_rest,
        "numbers left": sum(
            numbers_left("".join(one["text"] for one in speech["segments"])) for speech in speeches
        ),
        "made": made,
        "of": of,
        "declined": len(speeches) - made,
        "asked once": sum(speech["n"] not in asked_twice for speech in speeches),
        "told to wait": len(part["told_to_wait"]),
        "added": len(part["usher_added"]),
        "beside speeches": len(part["beside"]) if "beside" in part else None,
        "beside not kept": "not kept in this record",
        "shortest": min((_length(speech) for speech in speeches if _made(speech)), default=None),
        "cents": part["cost_cents"],
        "counted how": "in whole cents" + (", when it was last read" if len(speeches) < of else ""),
        "nobody counted": "not counted by Anthropic",
        "estimate": _estimate(record),
        "local": spent,
        "beside": beside,
    }


def _made(speech: dict[str, Any]) -> bool:
    return speech["state"] == "delivered"


def _length(speech: dict[str, Any]) -> tuple[int, str]:
    """How many words a speech has, and whose it is."""
    words = "".join(one["text"] for one in speech["segments"]).split()
    return len(words), f"{speech['seat']}'s {speech['round']}"


def _checks(record: dict[str, Any]) -> tuple[dict[str, int], dict[str, int]]:
    """How many pointers were exact, relocated and unresolved: those at another speaker's words,
    and those at the motion or at the speaker's own."""
    at_others, at_the_rest = dict.fromkeys(CHECKS, 0), dict.fromkeys(CHECKS, 0)
    for speech, marks in zip(record["speeches"], record["hosted"]["marks"], strict=True):
        for mark, pin in zip(marks, pins_of(speech), strict=True):
            other = at_another_speaker(mark, record, speech["n"])
            (at_others if other else at_the_rest)[pin["check"]] += 1
    return at_others, at_the_rest


def _estimate(record: dict[str, Any]) -> float | None:
    """What a hosted sitting cost by its tokens, each at the list price of the model that used
    it, and by the time it ran. None when the service gave no count, or a price is not listed.

    The record holds what each speaker used, and what the whole session did: the rest is the
    usher's."""
    part, speeches = record["hosted"], record["speeches"]
    if part["usage"] is None or part["active_seconds"] is None:
        return None
    ushers = {
        name: used - sum(speech["usage"].get(name) or 0 for speech in speeches)
        for name, used in part["usage"].items()
    }
    used = [(speech["model"], speech["usage"]) for speech in speeches]
    costs = [
        estimate_cost(model, usage, summed=True)
        for model, usage in [*used, (agents.USHER_MODEL, ushers)]
    ]
    if None in costs:
        return None
    return sum(costs) + part["active_seconds"] * RUNNING_HOUR / 3600


def _together(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """All the sittings as one, with a cost only when every one of them has it."""
    beside = "not every one has a local sitting like it"
    local = _sum_if_all(rows, "local")
    if local is not None:
        beside = f"the local sittings beside them: about {dollars(local)}"
    names = ("numbers left", "made", "of", "declined", "asked once", "told to wait", "added")
    return {
        **{
            kind: {check: sum(row[kind][check] for row in rows) for check in CHECKS}
            for kind in ("at others", "at the rest")
        },
        **{name: sum(row[name] for row in rows) for name in names},
        "beside speeches": _sum_if_all(rows, "beside speeches"),
        "beside not kept": "not kept in every record",
        "shortest": min((row["shortest"] for row in rows if row["shortest"]), default=None),
        "cents": _sum_if_all(rows, "cents"),
        "counted how": "the whole cents added up",
        "nobody counted": "not counted by Anthropic for every sitting",
        "estimate": _sum_if_all(rows, "estimate"),
        "local": local,
        "beside": beside,
    }


def _sum_if_all(rows: list[dict[str, Any]], name: str) -> Any:
    values = [row[name] for row in rows]
    return None if None in values else sum(values)


def _lines(row: dict[str, Any]) -> list[str]:
    cost = row["nobody counted"]
    if row["cents"] is not None:
        cents_ = printer.counted(row["cents"], "cent")
        cost = f"{cents_} by Anthropic's own count, {row['counted how']}"
    estimate = "no estimate of it can be made here"
    if row["estimate"] is not None:
        estimate = f"about {dollars(row['estimate'])} by the tokens and the time it ran"
    beside = row["beside"] + ("" if row["local"] is None else ", for the speeches alone")
    more = row["beside speeches"]
    words, whose = row["shortest"] or (0, "")
    shortest = f"{printer.counted(words, 'word')}, {whose}" if whose else "none was made"
    return [
        f"pointers at another speaker: {_as_checked(row['at others'])}",
        f"pointers at the motion or its own speech: {_as_checked(row['at the rest'])}",
        f"numbers like a pointer's left in the speeches, not checked: {row['numbers left']}",
        f"{row['made']} of {row['of']} speeches made, {row['declined']} declined; nobody was asked "
        f"twice for {row['asked once']} of them",
        f"the shortest speech made: {shortest}",
        "written beside the speeches, and no part of them: "
        f"{row['beside not kept'] if more is None else printer.counted(more, 'time')}",
        f"speakers told to wait: {row['told to wait']}; the usher added to its message: "
        f"{printer.counted(row['added'], 'time')}",
        f"cost, with the usher and the running time: {cost}; {estimate}",
        beside,
    ]


def _as_checked(checks: dict[str, int]) -> str:
    return ", ".join(f"{checks[check]} {check}" for check in CHECKS)


def _local_beside(record: dict[str, Any]) -> tuple[str, float] | None:
    """The first finished local sitting on the same motion, by the same model at the same effort,
    whose speakers were handed no past ruling: its file and its estimated cost."""
    found = []
    for path in sorted(Path(SITTINGS).glob("*.json")):
        try:
            other = load(path)
            alike = (
                "hosted" not in other
                and other["motion"] == record["motion"]
                and other["provenance"] == record["provenance"]
                and len(other["speeches"]) == len(chair.order())
                and all(
                    other["settings"][name] == record["settings"][name]
                    for name in ("model", "effort")
                )
                and not (other.get("book") or {}).get("handed")
            )
            if alike:
                spent, unpriced = sitting_cost(other["speeches"])
                if not unpriced:
                    found.append((other["started"], str(path), spent))
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return min(found)[1:] if found else None
