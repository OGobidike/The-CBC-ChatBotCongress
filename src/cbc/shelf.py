"""The commands of the Book of Precedent: `cbc book enter`, `show`, `find` and `check`.

They are part of the command line in cli.py, which hands them on to here. None of them calls
Claude, so none of them needs a key or costs anything. What the Book is and what its rules are
is in precedent.py; this module reads and writes its files, and prints.
"""

import argparse
import json
import os
from pathlib import Path
from typing import Any, TextIO

from cbc import chair, cli, judge, precedent, printer, ruling
from cbc.hosted import CHAIR as HOSTED_CHAIR
from cbc.record import load, verify
from cbc.sentences import split

RULINGS = "rulings"
SITTINGS = "sittings"
ENTER = "Enter it with: cbc book enter"
WHAT_THE_BOOK_SAYS = (
    "A ruling in the Book says which side's case was argued best. It never says that the "
    "motion is true or false."
)
STAND_IN = (
    "This Book holds rulings by a stand-in for Claude, to test the chamber. No model judged "
    "those sittings."
)


def add_commands(commands: Any, help_format: Any) -> None:
    """Add `cbc book` and what it can do to the parser."""
    book = commands.add_parser(
        "book",
        formatter_class=help_format,
        help="keep past rulings, and hand them to later sittings",
        description=(
            "The Book of Precedent, in the folder book/: one short file for every ruling, with "
            "a history of what later rulings did to it. A sitting on a question the Book holds "
            "is handed the ruling that stands. Its own ruling, if it settles the question, then "
            f"follows that one or overturns it. {WHAT_THE_BOOK_SAYS} No API key, no network."
        ),
    )
    does = book.add_subparsers(dest="book_command", required=True)
    does.add_parser(
        "enter",
        formatter_class=help_format,
        help="enter every ruling in rulings/ that is not in the Book yet",
        description=(
            "Enter every ruling in rulings/ that is not in the Book yet, in the order they were "
            "judged. It takes no file names: to leave a ruling out, its file has to be taken "
            "away first. A file that cbc tally would list apart is left out, with the reason; a "
            "motion that is not on the docket is no such reason here."
        ),
    )
    show = does.add_parser(
        "show",
        formatter_class=help_format,
        help="print the Book, or one case of it",
        description=(
            "Print every question in the Book, what stands on it, and how often the house ruled "
            "the same way when a question came back. With a case, print that case in full."
        ),
    )
    show.add_argument("case", nargs="?", help="a case, as in case-001 or 1")
    find = does.add_parser(
        "find",
        formatter_class=help_format,
        help="print what a sitting on a motion would be handed",
        description=(
            "Print what the Book holds on a motion, as a sitting on it would be handed it. The "
            "Book is searched by words and not by meaning."
        ),
    )
    find.add_argument("motion", help="the motion, in quotes")
    add_question_flags(find)
    does.add_parser(
        "check",
        formatter_class=help_format,
        help="check the Book, and build it again from the rulings",
        description=(
            "Check the Book: every version against the one before it, every standing and every "
            "change against the entries, and every entry against its ruling file and record, "
            "built again. It also names what is still to be judged or entered, every finished "
            "sitting that has no ruling the Book holds or can take, and every record that is not "
            "a whole sitting. A check that passes shows that the Book agrees with those files. It "
            "is not a signature."
        ),
    )


def add_question_flags(parser: argparse.ArgumentParser) -> None:
    """The flags that say how a motion stands to a question the Book holds in other words."""
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "--same",
        metavar="CASE",
        help="the motion asks the same question as this case, the same way round",
    )
    which.add_argument(
        "--reversed",
        metavar="CASE",
        help="the motion denies the motion of this case: one is true exactly when the other is "
        "false",
    )
    which.add_argument(
        "--apart",
        action="store_true",
        help="the motion shares words with one in the Book, and asks another question",
    )


def run(args: argparse.Namespace, out: TextIO) -> int:
    try:
        cases = _read()
    except (OSError, ValueError) as error:
        print(cli._message(str(error)), file=out)
        return 1
    if args.book_command == "enter":
        return _enter(cases, out)
    if args.book_command == "show":
        return _show(cases, args.case, out)
    if args.book_command == "find":
        return _find(cases, args, out)
    return _check(cases, out)


def _folder() -> Path:
    return Path(precedent.FOLDER)


def _path(name: str) -> Path:
    return _folder() / f"{name}.json"


def _read() -> list[dict[str, Any]]:
    """The Book in the current folder, checked as far as its own files go. Raises OSError, or
    ValueError in plain words."""
    where = f"{precedent.FOLDER}/"
    _not_from_a_folder_inside()
    try:
        read = precedent.load(_folder())
    except OSError as error:
        raise ValueError(f"The Book in {where} could not be read: {cli._why(error)}.") from error
    except ValueError as error:
        raise ValueError(f"The Book in {where} does not hold: {error}.") from error
    found = precedent.faults(read)
    if found:
        listed = "\n".join(f"  {fault}" for fault in found)
        raise ValueError(f"The Book in {where} does not hold:\n{listed}")
    return [case for _, case in read]


def _not_from_a_folder_inside() -> None:
    """Refuse to take a Book for an empty one when the command was run from a folder inside the
    one that holds it."""
    if _folder().exists():
        return
    for above in Path.cwd().parents:
        if (above / _path(precedent.case_name(1))).is_file():
            raise ValueError(
                f"There is no Book in this folder, and there is one in {printer.path(above)}. "
                "Run the command from there."
            )


def _all_written(cases: list[dict[str, Any]]) -> None:
    if precedent.behind(cases):
        raise ValueError(f"The Book has a change still to be written.\n{ENTER}")


def _unfrozen() -> list[str]:
    """What the Book rests on that is no longer as it was frozen."""
    found = []
    if precedent.words_have_changed():
        found.append("the words put to the speakers have changed since they were frozen")
    plan = Path(precedent.PLAN)
    if plan.is_file() and precedent.plan_has_changed(plan.read_bytes()):
        found.append(f"{precedent.PLAN} has changed since it was frozen")
    return found


def for_a_sitting(args: argparse.Namespace, provenance: str) -> dict[str, Any] | None:
    """What the Book holds on the motion of a sitting about to begin, or None. Raises
    ValueError, in plain words, for anything that should stop it before a request is sent."""
    cases = _read()
    if provenance == "live" and cases and _kind(cases) != "live":
        raise ValueError(f"{STAND_IN} A live sitting cannot be handed one.")
    _all_written(cases)
    held = precedent.before_a_sitting(
        cases,
        args.motion,
        same=args.same,
        other_way=args.reversed,
        apart=args.apart,
        unseen=args.unseen,
    )
    _all_frozen(held)
    _all_built_again(cases, held)
    return held


def _all_built_again(cases: list[dict[str, Any]], held: dict[str, Any] | None) -> None:
    """Refuse to hand over a ruling, or to keep one from the speakers, while a case on its
    question is not what its ruling file and its record give. A case file changed by hand would
    otherwise be paid for first and found afterwards."""
    if held is None or held["ruling"] is None:
        return
    for number, case in enumerate(cases):
        entry = precedent.entry_of(case)
        if entry["question"] != held["question"]:
            continue
        missing, why = _built_again(cases[:number], entry)
        if missing:
            raise ValueError(
                f"{case['case']} cannot be built again: {printer.path(missing)} is not here."
            )
        if why:
            raise ValueError(
                f"{case['case']} is not what its ruling file and its record give: {why}."
            )


def _all_frozen(held: dict[str, Any] | None) -> None:
    """Refuse a sitting on a question of the Book once the plan or the fixed words have moved."""
    changed = _unfrozen() if held is not None and held["question"] is not None else []
    if changed:
        raise ValueError(f"No sitting on a question in the Book is held: {changed[0]}.")


def to_carry_on(record: dict[str, Any]) -> None:
    """Refuse to carry a sitting on in other fixed words than it began with. Raises ValueError."""
    book = record.get("book")
    if book and book["handed"] and book["words"] != precedent.words_sha256():
        raise ValueError(
            "This sitting began with other words around its past ruling than this version of the "
            "program has, so it would be held in two wordings. Carry it on with the version it "
            "began with."
        )


def before_it_spends(record: dict[str, Any]) -> list[str]:
    """What to say of a sitting before anything is spent on it: that the Book could never take a
    ruling on it, that it is held on another model, other settings or other characters than the
    sitting whose ruling it meets, or that an earlier one on its question is not entered yet."""
    said = []
    if _judge_speaks(record) and _folder().exists():
        said.append(
            "The Book will never take a ruling on this sitting: it takes rulings by "
            f"{judge.DEFAULT_JUDGE} alone, and here that model is a speaker."
        )
    met = _that_stands(record)
    unlike = "" if met is None else _unlike(met, record)
    if unlike:
        said.append(
            f"This sitting is not held as {met['case']} was: {unlike}. "
            "So a difference between the two rulings may come from that. The plan asks for the "
            "same model, settings and characters."
        )
    late = _not_entered_yet(record)
    if late:
        said.append(
            "The plan asks that every earlier sitting on a question is judged and entered before "
            f"the next is held. Not so yet: {', '.join(late)}. So what stands on this question "
            "may still change."
        )
    return said


def _judge_speaks(record: dict[str, Any]) -> bool:
    """Whether a sitting is held on the one judge the Book takes, so that no ruling on it enters."""
    return record["settings"]["model"] == judge.DEFAULT_JUDGE


def _could_enter(record: dict[str, Any]) -> bool:
    """Whether the Book could take a ruling on a finished sitting: the judge would rule on it,
    and its record gives all that a case keeps."""
    return (
        judge.unfinished(record) is None
        and precedent.leaves_out(record) is None
        and not _judge_speaks(record)
    )


def _not_entered_yet(record: dict[str, Any]) -> list[str]:
    """The other finished sittings on this one's question that the Book holds no ruling on, and
    could. None when there is no Book, or when it cannot be read: a sitting carried on needs
    neither."""
    if not _folder().exists():
        return []
    try:
        cases = _read()
        waiting, _ = _waiting(cases)
        unjudged, _ = _outside_the_book(cases, waiting)
        refused = {name for name, _ in _cannot_enter(cases, waiting)}
        asks = _asks(cases, record)
        if asks is None:
            return []
        held = {path: load(path) for path in unjudged}
    except (OSError, ValueError):
        return []
    for entry in waiting:
        if entry["name"] not in refused:
            held[entry["sheet"]["record"]["file"]] = json.loads(entry["record_bytes"])
    return sorted(
        printer.path(path)
        for path, one in held.items()
        if _could_enter(one)
        and _asks(cases, one) == asks
        and judge.sitting_of(one) != judge.sitting_of(record)
    )


def _asks(cases: list[dict[str, Any]], record: dict[str, Any]) -> str | None:
    """The question of the Book a sitting was held on, or None. One that was new when the sitting
    was held may have entered since, so then its motion is looked up."""
    if record.get("book") and record["book"]["question"]:
        return record["book"]["question"]
    found = precedent.known(cases, record["motion"])
    return None if found is None else found[0]


def _that_stands(record: dict[str, Any]) -> dict[str, Any] | None:
    """The case whose ruling a sitting meets, handed to its speakers or kept from them. None too
    when the Book no longer gives it: a sitting carried on from its file needs no Book."""
    past = record["book"]["ruling"] if "book" in record else None
    if past is None:
        return None
    try:
        return precedent.case_named(_read(), past["case"])
    except ValueError:
        return None


def _unlike(met: dict[str, Any], record: dict[str, Any]) -> str:
    """Each setting that differs, now and then, by its name in the record, whether one of the two
    alone is hosted, and each speaker with another character file. Empty when they are held
    alike."""
    entry, now = precedent.entry_of(met), record["settings"]
    then = entry["held_with"]
    here, there = (one.get("chair") == HOSTED_CHAIR for one in (now, then))
    # A hosted sitting has none of these three to choose, so the road itself is named instead.
    passed_over = {"chair", "fallbacks", "max_tokens"} if here != there else set()
    differ = [
        f"{name} is {now.get(name)} here and was {then.get(name)} there"
        for name in sorted((then.keys() | now.keys()) - passed_over)
        if then.get(name) != now.get(name)
    ]
    if here and not there:
        differ.append("it is held on Claude Managed Agents, and that one was not")
    if there and not here:
        differ.append("that one was held on Claude Managed Agents, and this one is not")
    try:
        differ += [
            f"the character file of {seat} is another one"
            for seat, file in sorted(precedent.characters(record).items())
            if file != entry["characters"].get(seat)
        ]
    except ValueError as error:  # a record changed by hand
        differ.append(str(error))
    return precedent.on_one_line("; ".join(differ))


def _kind(cases: list[dict[str, Any]]) -> str:
    return precedent.entry_of(cases[0])["provenance"]


# --- cbc book enter -------------------------------------------------------------------------


def _enter(cases: list[dict[str, Any]], out: TextIO) -> int:
    changed = _unfrozen()
    if changed:
        print(cli._message(f"Nothing was entered: {changed[0]}."), file=out)
        return 1
    try:
        waiting, left_out = _waiting(cases)
    except OSError as error:
        print(cli._fill(f"{RULINGS}/ could not be read: {cli._why(error)}."), file=out)
        return 1
    entered, failed = 0, False
    try:
        _write_changes(cases, out)
        for entry in waiting:
            name = entry["name"]
            try:
                case = _new_case(cases, entry)
            except ValueError as error:
                left_out.append((name, str(error)))
                failed = True
                continue
            path = _path(case["case"])
            try:
                ruling.save(case, path, replace=False)
            except FileExistsError:
                said = f"{printer.path(path)} is there already: another run entered it. Stopped."
                print(cli._fill(said), file=out)
                return 1
            print(cli._message(_entered(cases, case, name)), file=out)
            cases.append(case)
            entered += 1
            _write_changes(cases, out)
    except (OSError, UnicodeEncodeError) as error:
        where = f"{precedent.FOLDER}/"
        print(cli._fill(f"The Book could not be written in {where}: {cli._why(error)}."), file=out)
        return 1
    if not entered:
        print("No ruling was waiting to be entered.", file=out)
    if left_out:
        files = printer.counted(len(left_out), "file")
        print(f"Left out of the Book: {files}.", file=out)
        for name, why in sorted(left_out):
            print(cli._message(f"  {printer.path(name)}: {_ended(why)}"), file=out)
    print(cli._fill(f"The Book holds {printer.counted(len(cases), 'case')}."), file=out)
    if cases and _kind(cases) == "stand-in":
        print(cli._fill(STAND_IN), file=out)
    return 1 if failed else 0


def _new_case(cases: list[dict[str, Any]], waiting: dict[str, Any]) -> dict[str, Any]:
    """The case a waiting ruling gives on top of those already there. Raises ValueError, in
    plain words, when it gives none, or one that this Book could not hold."""
    name = waiting["name"]
    try:
        made = Path(name).read_bytes()
    except OSError as error:
        raise ValueError(f"it could not be read: {cli._why(error)}") from error
    entry = precedent.new_entry(
        cases, waiting["sheet"], Path(name).as_posix(), made, waiting["record_bytes"]
    )
    case = precedent.new_case(len(cases) + 1, entry)
    with_it = precedent.caught_up([*cases, case])
    found = precedent.faults([(one["case"], one) for one in with_it])
    if found:
        raise ValueError(f"the Book would not hold with it: {found[0]}")
    return case


def _waiting(
    cases: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """The ruling files in rulings/ that are not in the Book and can enter it, in the order
    they were judged, and every other file that is not in it, with why.

    The rules are the tally's own (ruling.tally): one judge at one effort, the frozen rubric
    and instructions, the record as it was judged, and only the first judging of a sitting.
    Every motion is allowed, because an old question in new words is on no docket."""
    counted, apart = _by_the_tallys_rules()
    inside = {precedent.entry_of(case)["ruling"]["file"] for case in cases}
    sittings = {precedent.entry_of(case)["sitting"]: case["case"] for case in cases}
    left_out = [(name, why) for name, why in apart if Path(name).as_posix() not in inside]
    waiting = []
    kind = _kind(cases) if cases else None
    if kind is None and counted:
        kind = "live" if any(_is_live(entry) for entry in counted) else "stand-in"
    for entry in counted:
        name, sheet = entry["name"], entry["sheet"]
        if Path(name).as_posix() in inside:
            continue
        if ruling.record_state(entry) != "checked":
            where = printer.path(sheet["record"]["file"])
            left_out.append((name, f"its record was not found at {where}, and the Book needs it"))
        elif sheet["provenance"] != kind:
            left_out.append(
                (name, f"it is {sheet['provenance']}, and the Book holds {kind} rulings")
            )
        elif sheet["sitting"] in sittings:
            left_out.append(
                (name, f"its sitting is in the Book already, as {sittings[sheet['sitting']]}")
            )
        else:
            waiting.append(entry)
    return sorted(waiting, key=lambda one: (one["sheet"]["judged"], one["name"])), left_out


def _is_live(entry: dict[str, Any]) -> bool:
    return entry["sheet"]["provenance"] == "live"


def _json_files(folder: str) -> list[str]:
    """The .json files in a folder, by name; none when it is not there. Raises OSError when it
    cannot be read, so that a folder that is shut is never taken for an empty one."""
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return []
    return sorted(str(Path(folder) / name) for name in names if name.endswith(".json"))


def _by_the_tallys_rules(
    paths: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Every ruling file in rulings/, or those named, split by the tally's rules into those that
    count and those listed apart, with why. The docket is left out: every motion found is
    allowed."""
    paths = _json_files(RULINGS) if paths is None else paths
    entries = [cli._tally_entry(path) for path in paths]
    motions = []
    for entry in entries:
        sheet = entry.get("sheet")
        record = sheet.get("record") if isinstance(sheet, dict) else None
        if isinstance(record, dict) and isinstance(record.get("motion"), str):
            motions.append(record["motion"])
    found = ruling.tally(entries, motions)
    counts = {entry["name"] for entry in found["counted"]}
    plan = f"{judge.DEFAULT_JUDGE} at effort {judge.DEFAULT_JUDGE_EFFORT}"
    of = {entry["name"]: entry.get("sheet") for entry in entries}
    apart = []
    for name, why in found["apart"]:
        if "this tally counts" in why:  # the tally's own flags mean nothing here
            by = of[name]["judge"]
            why = f"it was judged by {by['model']} at effort {by['effort']}; the Book takes {plan}"
        apart.append((name, why))
    return [entry for entry in entries if entry["name"] in counts], apart


def _write_changes(cases: list[dict[str, Any]], out: TextIO) -> None:
    """Add to each case the versions the entries give and its file does not hold yet."""
    for case, change, by in precedent.behind(cases):
        at = next(place for place, held in enumerate(cases) if held["case"] == case["case"])
        cases[at] = precedent.with_change(cases[at], change, precedent.case_named(cases, by))
        ruling.save(cases[at], _path(case["case"]))
        version = len(cases[at]["versions"])
        print(cli._fill(f"{case['case']}, version {version}: {change} by {by}."), file=out)


def _entered(cases: list[dict[str, Any]], case: dict[str, Any], name: str) -> str:
    """What is said of a case as it enters."""
    entry = precedent.entry_of(case)
    lines = [f"{case['case']}: {printer.path(name)}", f"  {_plain_motion(entry)}"]
    lines.append(f"  {_what_it_settled(entry)}")
    if entry["question"] == case["case"]:
        near = precedent.touching(cases, entry["motion"])
        if near:
            shared = ", ".join(near[0]["shared"])
            lines.append(
                f"  It opens a question of its own, though it shares words with {near[0]['case']} "
                f"({shared})."
            )
    for later, earlier in precedent.out_of_order([*cases, case]):
        if later == case["case"]:
            lines.append(f"  {_judged_before(earlier)}")
    return "\n".join(lines)


def _judged_before(earlier: str) -> str:
    return (
        f"It was judged before {earlier} and entered after it. A Book built again from the same "
        "rulings would number the two the other way."
    )


def _plain_motion(entry: dict[str, Any]) -> str:
    return precedent.on_one_line(entry["motion"])


def _what_it_settled(entry: dict[str, Any]) -> str:
    """A case in a sentence or two: the side it holds, and what it did to the one standing."""
    standing = entry["standing"]
    if entry["holds"] is None:
        return f"It settles nothing: {_ended(entry['settles_nothing_because'])}"
    how_far = precedent.margins(entry)
    held = f"The best argued case was the one {entry['holds']} this motion ({how_far})."
    way = "the same way" if standing["same_way"] else "the other way"
    did = {
        precedent.FIRST: "It is the first to settle this question.",
        precedent.FOLLOWS: f"It follows {standing['case']}.",
        precedent.OVERTURNS: f"It overturns {standing['case']}.",
        precedent.WITHOUT: (
            f"{standing['case']} stood when it entered, and its speakers were not handed it. It "
            f"went {way}, and neither follows {standing['case']} nor overturns it."
        ),
    }[standing["kind"]]
    return f"{held} {did}"


def _ended(text: str) -> str:
    return text if text.endswith(".") else text + "."


# --- cbc book show and find -----------------------------------------------------------------


def _show(cases: list[dict[str, Any]], given: str | None, out: TextIO) -> int:
    if not cases:
        print(f"The Book is empty: there is no case in {precedent.FOLDER}/.", file=out)
        return 0 if given is None else 1
    if given is not None:
        try:
            case = precedent.case_named(cases, given)
        except ValueError as error:
            print(cli._message(str(error)), file=out)
            return 1
        _one_case(cases, case, out)
        return 0
    questions = list(dict.fromkeys(precedent.entry_of(case)["question"] for case in cases))
    stands = precedent.reckon(cases)["stands"]
    held = printer.counted(len(cases), "case")
    asked = printer.counted(len(questions), "question")
    print(cli._fill(f"THE BOOK OF PRECEDENT  {held} on {asked}"), file=out)
    if _kind(cases) == "stand-in":
        print(cli._fill(STAND_IN), file=out)
    for question in questions:
        first = precedent.entry_of(precedent.case_named(cases, question))
        print(file=out)
        print(cli._fill(_plain_motion(first)), file=out)
        standing = stands.get(question)
        said = "Nothing stands on it." if standing is None else f"{standing} stands."
        print(cli._message(f"  {said}"), file=out)
        for case in cases:
            entry = precedent.entry_of(case)
            if entry["question"] == question:
                print(cli._message(f"  {_in_the_list(case, entry, first)}"), file=out)
    print(file=out)
    for later, earlier in precedent.out_of_order(cases):
        print(cli._message(f"{later}: {_judged_before(earlier)}"), file=out)
    for line in _returns(cases):
        print(cli._message(line), file=out)
    print("\n" + cli._fill(WHAT_THE_BOOK_SAYS), file=out)
    return 0


def _in_the_list(case: dict[str, Any], entry: dict[str, Any], first: dict[str, Any]) -> str:
    asked = ""
    if entry["turned"]:
        asked = f'Asked the other way round: "{_plain_motion(entry)}" '
    elif not precedent.same_words(entry["motion"], first["motion"]):
        asked = f'Asked as: "{_plain_motion(entry)}" '
    return f"{case['case']}: {asked}{_what_it_settled(entry)}"


def _returns(cases: list[dict[str, Any]]) -> list[str]:
    """How often the house ruled the same way when a question came back, with the standing
    ruling on the table and without it, and by how the question was worded."""
    back, before = precedent.returns(cases), _held_before(cases)
    if not back:
        return ["No question has come back yet with a ruling standing on it.", *before]
    lines = ["When a question came back with a ruling standing on it:"]
    arms = ((True, "with that ruling on the table"), (False, "without it"))
    for handed, arm in arms:
        rows = [row for row in back if row["handed"] is handed]
        settled = [row for row in rows if row["same_way"] is not None]
        if not settled:
            lines.append(f"  {arm}: no sitting that settled the question.")
        else:
            same = sum(row["same_way"] for row in settled)
            lines.append(
                f"  {arm}: the house ruled the same way in {ruling.share(same, len(settled))}."
            )
        for way in ("same words", "other words", "turned round"):
            worded = [row for row in settled if row["way"] == way]
            if worded:
                same = sum(row["same_way"] for row in worded)
                lines.append(f"  - {_ASKED[way]}: {ruling.share(same, len(worded))}")
        if len(rows) > len(settled):
            count = printer.counted(len(rows) - len(settled), "sitting")
            lines.append(f"  - {count} that settled nothing, counted in neither figure")
    lines.append("Each of them, against the ruling that stood when it was held:")
    said = {True: "the same way", False: "the other way", None: "settled nothing"}
    for row in back:
        arm = "with" if row["handed"] else "without"
        lines.append(
            f"  {row['case']}, {arm} {row['past']}: {said[row['same_way']]} "
            f"({_held_with(_case(cases, row['case']))})"
        )
    held = [
        precedent.entry_of(_case(cases, name))
        for row in back
        for name in (row["case"], row["past"])
    ]
    alike = [(one["held_with"], one["record"]["speakers"], one["characters"]) for one in held]
    if any(one != alike[0] for one in alike):
        lines.append(
            "These sittings, and the rulings they came back to, were not all held on one model "
            "with one set of settings and characters. So a difference between the two counts may "
            "come from that."
        )
    return lines + before


def _held_before(cases: list[dict[str, Any]]) -> list[str]:
    names = precedent.held_before(cases)
    if not names:
        return []
    return [
        f"In neither count: {', '.join(names)}. The record names no past ruling, so nothing was "
        "handed to the speakers or kept from them."
    ]


def _case(cases: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next(case for case in cases if case["case"] == name)


def _held_with(case: dict[str, Any]) -> str:
    """The models that spoke in a case's sitting, and the effort they were asked for."""
    entry = precedent.entry_of(case)
    spoke = " and ".join(entry["record"]["speakers"])
    return f"{precedent.on_one_line(spoke)}, effort {entry['held_with'].get('effort')}"


_ASKED = {
    "same words": "asked in the same words",
    "other words": "asked in other words",
    "turned round": "asked the other way round",
}


_THE_THREE = (
    "the first",
    "the second, with every speaker under another letter",
    "the third, with the letters of the first",
)


def _one_case(cases: list[dict[str, Any]], case: dict[str, Any], out: TextIO) -> None:
    entry = precedent.entry_of(case)

    def say(text: str) -> None:
        print(cli._message(text), file=out)

    say(f"{case['case'].upper()}  judged {entry['judged']}")
    if entry["provenance"] == "stand-in":
        say(STAND_IN)
    say(f"Motion: {_plain_motion(entry)}")
    if entry["question"] != case["case"]:
        round_ = "the other way round from" if entry["turned"] else "the same way round as"
        say(f"Question: {entry['question']}, asked {round_} there")
    if entry["told"] is not None:
        say(_said_by_hand(entry["told"]))
    say(_what_it_settled(entry))
    if entry["reason_left_out"]:
        say(f"The judge's deciding reason is left out, because {entry['reason_left_out']}.")
    if entry["reason"]:
        say(f"The judge's deciding reason, with the sides in place of the seats: {entry['reason']}")
    say("What each of the three rulings named:")
    for which, one in zip(_THE_THREE, entry["rulings"], strict=True):
        what = f"{one['speaker']}, {one['side']} ({one['margin']})" if one else "no ruling"
        say(f"  {which}: {what}")
    if entry["judge"]["seed"] == "given":
        say("The judge's seed was given by hand, and not taken from the record.")
    say(f"It was held on {_held_with(case)}.")
    table = entry["table"]
    if table is not None:
        say(_on_its_table(table))
    for later, earlier in precedent.out_of_order(cases):
        if later == case["case"]:
            say(_judged_before(earlier))
    say("Its history, by the day of the ruling that made each version:")
    for version in case["versions"]:
        by = f" by {version['by']}" if "by" in version else ""
        say(f"  version {version['version']}, {version['judged']}: {version['change']}{by}")
    say(f"Its ruling: {printer.path(entry['ruling']['file'])}")
    say(f"Its record: {printer.path(entry['record']['file'])}")
    standing = precedent.reckon(cases)["stands"].get(entry["question"])
    if standing == case["case"]:
        say("It stands on its question.")
    elif standing is not None:
        say(f"What stands on its question is {standing}.")


def _said_by_hand(told: dict[str, str]) -> str:
    if told["flag"] == "apart":
        return f"It shares words with {told['of']}, and was set apart from it by hand (--apart)."
    return f"That it asks this question was said by hand (--{told['flag']} {told['of']})."


def _on_its_table(table: dict[str, Any]) -> str:
    which = f"{table['case']}, version {table['version']}"
    if not table["handed"]:
        return f"This sitting was held without {which}, and says so in its record."
    by = table["by"]
    if not by:
        return f"Its speakers were handed {which}, and no speech read it back."
    who = ", ".join(f"{seat} {count}" for seat, count in sorted(by.items()))
    count = printer.counted(sum(by.values()), "speech", "speeches")
    return f"Its speakers were handed {which}, and {count} read it back ({who})."


def _find(cases: list[dict[str, Any]], args: argparse.Namespace, out: TextIO) -> int:
    if not split(args.motion):
        print('Give the motion in quotes, as in: cbc book find "This house would ..."', file=out)
        return 2
    try:
        _all_written(cases)
        held = precedent.before_a_sitting(
            cases, args.motion, same=args.same, other_way=args.reversed, apart=args.apart
        )
        _all_frozen(held)
        _all_built_again(cases, held)
    except ValueError as error:
        print(cli._message(str(error)), file=out)
        return 2
    if cases and _kind(cases) == "stand-in":
        print(cli._fill(STAND_IN), file=out)
    if held is None or held["question"] is None:
        said = (
            "The Book holds nothing on this motion. It is searched by words and not by meaning, "
            "so the same question in quite other words would not be found."
        )
        print(cli._fill(said), file=out)
        return 0
    past = held["ruling"]
    if past is None:
        said = f"The house has met this question before ({held['question']}), and nothing stands."
        print(cli._fill(said), file=out)
        return 0
    said = f"{past['case']} stands on this question. A sitting on this motion is handed this:"
    print(cli._fill(said), file=out)
    for paragraph in past["text"].split("\n\n"):
        print(cli._message(f"  {paragraph}"), file=out)
    return 0


# --- cbc book check -------------------------------------------------------------------------


def _check(cases: list[dict[str, Any]], out: TextIO) -> int:
    """Everything `_read` checked already, then each entry built again from its files."""
    found = [f"{case['case']}: {why}" for case, why in _late(cases)] + _unfrozen()
    try:
        counted, apart = _by_the_tallys_rules()
        waiting, _ = _waiting(cases)
        without, not_whole = _outside_the_book(cases, waiting)
    except OSError as error:
        print(cli._fill(f"A folder could not be read: {cli._why(error)}."), file=out)
        return 1
    counts = {Path(entry["name"]).as_posix() for entry in counted}
    whys = {Path(name).as_posix(): why for name, why in apart}
    absent, notes = [], []
    for number, case in enumerate(cases):
        entry = precedent.entry_of(case)
        missing, why = _built_again(cases[:number], entry)
        name = entry["ruling"]["file"]
        if missing:
            absent.append((case["case"], missing))
        elif why is None and name not in counts:
            why = f"its ruling file no longer counts: {whys.get(name, 'it is not in rulings/')}"
            if name in whys and _by_the_tallys_rules([name])[0]:
                notes.append(
                    f"{case['case']}: another judging of its sitting is in {RULINGS}/ too, and "
                    "would have been taken first. The Book keeps the one it entered."
                )
                why = None
        if why:
            found.append(f"{case['case']}: {why}")
        elif entry["table"] and entry["table"]["words"] != precedent.words_sha256():
            notes.append(
                f"{case['case']}: the past ruling its speakers were handed was put in earlier "
                "words, so its text was not built again."
            )
    notes += [f"{late}: {_judged_before(early)}" for late, early in precedent.out_of_order(cases)]
    could_not = _cannot_enter(cases, waiting) if not found else []
    if could_not:
        refused = {name for name, _ in could_not}
        can = [entry for entry in waiting if entry["name"] not in refused]
        without, not_whole = _outside_the_book(cases, can)
    if found:
        listed = "\n".join(f"  {fault}" for fault in found)
        print(cli._message(f"The Book does not hold:\n{listed}"), file=out)
    elif absent:
        built = f"{len(cases) - len(absent)} of {printer.counted(len(cases), 'case')}"
        said = f"The Book could not be checked whole: {built} built again from ruling and record."
        print(cli._fill(said), file=out)
    else:
        built = printer.counted(len(cases), "case")
        print(cli._fill(f"The Book holds: {built} built again from ruling and record."), file=out)
    for name, missing in absent:
        said = f"{name} was not built again: {printer.path(missing)} was not found from here."
        print(cli._fill(said), file=out)
    for note in notes:
        print(cli._message(note), file=out)
    if could_not:
        rulings = printer.counted(len(could_not), "ruling")
        listed = "\n".join(f"  {printer.path(name)}: {_ended(why)}" for name, why in could_not)
        print(cli._message(f"{rulings} in {RULINGS}/ cannot enter the Book:\n{listed}"), file=out)
    if without:
        sittings = printer.counted(len(without), "finished sitting")
        listed = "\n".join(f"  {printer.path(name)}" for name in without)
        said = f"{sittings} in {SITTINGS}/ with no ruling the Book holds or can take:"
        print(cli._message(f"{said}\n{listed}"), file=out)
    if not_whole:
        count = len(not_whole)
        said = f"{printer.counted(count, 'record')} in {SITTINGS}/ that "
        said += "is not a whole sitting:" if count == 1 else "are not a whole sitting:"
        listed = "\n".join(f"  {printer.path(name)}: {_ended(why)}" for name, why in not_whole)
        print(cli._message(f"{said}\n{listed}"), file=out)
    if len(waiting) > len(could_not):
        rulings = printer.counted(len(waiting) - len(could_not), "ruling")
        print(cli._message(f"{rulings} in {RULINGS}/ not in the Book yet.\n{ENTER}"), file=out)
    if cases and _kind(cases) == "stand-in":
        print(cli._fill(STAND_IN), file=out)
    return 1 if found or absent or could_not else 0


def _cannot_enter(
    cases: list[dict[str, Any]], waiting: list[dict[str, Any]]
) -> list[tuple[str, str]]:
    """The waiting rulings that `cbc book enter` would refuse, with why. Nothing is written."""
    refused = []
    for one in waiting:
        try:
            cases = precedent.caught_up([*cases, _new_case(cases, one)])
        except ValueError as error:
            refused.append((one["name"], str(error)))
    return refused


def _outside_the_book(
    cases: list[dict[str, Any]], waiting: list[dict[str, Any]]
) -> tuple[list[str], list[tuple[str, str]]]:
    """What is in sittings/ that no case is on and no waiting ruling is on: the finished sittings,
    never judged or judged only in a way the Book does not take, and the records that are not a
    whole sitting, with why. Whatever their motion, they are named, because one left out would
    otherwise go unseen."""
    entries = [precedent.entry_of(case) for case in cases]
    ruled = {entry["sitting"] for entry in entries}
    ruled |= {entry["sheet"]["sitting"] for entry in waiting}
    kept = {entry["record"]["file"] for entry in entries}
    finished, not_whole = [], []
    whole = len(chair.order())
    for path in _json_files(SITTINGS):
        try:
            record = load(path)
            faults = verify(record)
            fault = faults[0] if faults else precedent.leaves_out(record)
        except (OSError, ValueError, RecursionError):
            why = "it could not be read as a record"
        else:
            made = 0 if fault else len(record["speeches"])
            if made == whole:
                if judge.sitting_of(record) not in ruled:
                    finished.append(path)
                continue
            why = f"it stopped after {made} of {whole} speeches"
            if fault:
                why = f"it does not hold: {fault}"
        if Path(path).as_posix() not in kept:  # one the Book holds is told of as its case
            not_whole.append((path, why))
    return finished, not_whole


def _late(cases: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str]]:
    return [
        (case, f"its file does not say yet that it was {change} by {by}")
        for case, change, by in precedent.behind(cases)
    ]


def _built_again(
    before: list[dict[str, Any]], entry: dict[str, Any]
) -> tuple[str | None, str | None]:
    """An entry built again from its files, against the one in the Book: the file that is not
    here, if one is not, and what is wrong, if anything is."""
    read = {}
    for part, what in (("ruling", "ruling file"), ("record", "record")):
        name = entry[part]["file"]
        try:
            read[part] = Path(name).read_bytes()
        except FileNotFoundError:
            return name, None
        except (OSError, ValueError) as error:
            return None, f"its {what} could not be read: {cli._why(error)}"
        if judge.sha256(read[part]) != entry[part]["sha256"]:
            return None, f"its {what} is not the one that was entered (its SHA-256 differs)"
    try:
        sheet = ruling.load(entry["ruling"]["file"])
        again = precedent.new_entry(
            before, sheet, entry["ruling"]["file"], read["ruling"], read["record"]
        )
    except ValueError as error:
        return None, str(error)
    parts = [part for part in entry if again.get(part) != entry[part]]
    if parts:
        return None, f"built again, it differs in: {', '.join(parts)}"
    return None, None
