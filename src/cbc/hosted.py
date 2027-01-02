"""One sitting held on Claude Managed Agents: the speakers run as agents on Anthropic's side,
and the Chair and the record stay here.

A session of the service holds one sitting. For each speech the Chair sends the usher one
message that names a speaker. The usher passes the word on, the speaker asks for the floor
through a tool, and only this program replies to that tool: it hands the papers and the
Chair's call to the speaker whose turn it is, and tells anyone else to wait. So whatever the
usher does, no speech is taken out of order.

Nothing is remembered between two steps but the record and the service's own log of the
session. Whenever the connection is opened the log is read from its start, and what to do
next follows from it. So a lost connection, a stop by hand and a sitting carried on a week
later are one and the same case, and nothing is sent twice.
"""

import contextlib
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from time import sleep
from typing import Any, NoReturn, TextIO

import anthropic
import httpx2

from cbc import agents, chair, printer
from cbc.chamber import ReplyLost, check_it_can_be_held
from cbc.pointers import Reader, parts_of, segments, show
from cbc.record import MOTION, paper_sentences, save
from cbc.sentences import split

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_CAP = 15  # cents
CHAIR = "tool"  # how the Chair's call reaches a speaker, as the record's settings name it

# How often one speech is asked for before the sitting stops and says why.
TRIES = 3

# How long a stream may stay silent before it is taken for lost, in seconds, and the waits
# before each new connection. Both are counted again from the start once anything arrives.
QUIET = 120.0
PAUSES = (1, 2, 4, 8)

# A session can be at rest for a moment between the usher's work and a speaker's. Before anyone
# is asked again, and before the last count, the rest must have lasted this many seconds.
LASTS = 3

# The largest page of a log asked for at once.
PAGE = 100

PREVIEWS = ["agent.message"]
USAGE = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
MESSAGE, REPORT = "agent.message", "agent.thread_message_sent"
_BARE_REPORTS = ("ihavespoken", "iamwaiting")


class NotMade(Exception):
    """A speech was asked for as often as it may be, and was not made."""


class Ended(Exception):
    """The session is over on Anthropic's side, so its sitting cannot be carried on."""


class _Lost(Exception):
    """A stream ended, or an overloaded service refused, and it is worth another try."""


def new_part(cap: int) -> dict[str, Any]:
    """The part "hosted" of a record whose sitting has not begun."""
    return {
        "words": agents.words_sha256(),
        "session": None,
        "cap_cents": cap,
        "cost_cents": None,
        "active_seconds": None,
        "usage": None,
        "asked_again": [],
        "told_to_wait": [],
        "usher_added": [],
        "beside": [],
        "marks": [],
    }


def learn_cap(client: Any, record: dict[str, Any], path: str | Path) -> None:
    """Before a sitting is carried on, read its cap back from the service. A request that raised
    it may have been carried out though its reply was lost."""
    _Sitting(client, record, path).learn_cap()


def papers_for(record: dict[str, Any], n: int) -> tuple[str, str]:
    """What the speaker of speech `n` is handed: its papers, and the call.

    A hosted speaker remembers, so it is handed the motion once, and after that the last speech
    it made and every speech made since. It knows what it said, and not by what number an
    opponent may name it. Every sentence has its number and a line to itself: a line break
    inside one is folded, so no speech can forge a line of the Chair's.
    """
    seat, round_name = chair.order()[n - 1]
    turns = [speech for speech in record["speeches"][: n - 1] if speech["seat"] == seat]
    made = [speech for speech in turns if speech["state"] == "delivered"]
    first = (made or turns)[-1]["n"] if turns else 1
    papers = [] if turns else [MOTION]
    papers += [
        speech["n"]
        for speech in record["speeches"][first - 1 : n - 1]
        if speech["state"] == "delivered"
    ]
    return (
        "\n\n".join(_as_lines(record, paper) for paper in papers),
        chair.call(seat, round_name, record["settings"]["words"][round_name]),
    )


def _as_lines(record: dict[str, Any], paper: int) -> str:
    speech = None if paper == MOTION else record["speeches"][paper - 1]
    lines = [
        f"{paper}.{number} {' '.join(sentence.split())}"
        for number, sentence in enumerate(paper_sentences(record, paper), start=1)
    ]
    return "\n".join([agents.paper_title(paper, speech), *lines])


def run_sitting(
    client: Any,
    record: dict[str, Any],
    path: str | Path,
    personas: dict[str, str],
    out: TextIO,
    *,
    provenance: str,
    company: agents.Company | None,
    cap: int | None = None,
) -> bool:
    """Hold a hosted sitting until its nine speeches are in the record, or its cap stops it.

    `company` is what a new session is opened with; one carried on needs none. `cap` raises
    the cap of a sitting carried on. The record is saved as soon as the session is open and
    after every speech. Returns True when the sitting is finished, and False at the cap, also
    when it stopped the last speaker before that one had reported.
    """
    _check(record, personas, provenance, cap)
    sitting = _Sitting(client, record, path)
    if record["hosted"]["session"] is None:
        sitting.open(company)
    elif cap is not None and cap > record["hosted"]["cap_cents"]:
        sitting.raise_cap(cap)
    held = sitting.bring_up_to_date()
    printer.opening(record, out)
    for said in record["speeches"]:
        printer.recorded_speech(said, record, out)
    for n in range(held + 1, len(chair.order()) + 1):
        if sitting.stopped_before(n):
            printer.stopped_at_cap(record, out)
            return False
        seat, round_name = chair.order()[n - 1]
        printer.heading(seat, round_name, out)
        voice = _Voice(out, seat)
        try:
            made = sitting.make(n, voice)
        finally:
            voice.close()
        if not made:
            printer.stopped_at_cap(record, out)
            return False
        printer.notes(record["speeches"][n - 1], record, out)
    if sitting.cut_off:
        printer.cut_at_cap(record, out)
        return False
    printer.closing(record, out)
    return True


def _check(
    record: dict[str, Any], personas: dict[str, str], provenance: str, cap: int | None
) -> None:
    """Refuse a sitting with no cap, or one that would be held in two wordings."""
    part = record.get("hosted")
    if part is None:
        raise ValueError("this record is of a local sitting")
    check_it_can_be_held(record, personas, provenance)
    if type(part["cap_cents"]) is not int or part["cap_cents"] < 1:
        raise ValueError("no hosted sitting is opened without a cap of 1 cent or more")
    if cap is not None and part["session"] is not None and cap < part["cap_cents"]:
        raise ValueError(f"a cap can only be raised, and this one is {part['cap_cents']} cents")
    if part["words"] != agents.words_sha256():
        raise ValueError(
            "it began with other fixed words than this version of the program has, and would be "
            "held in two wordings"
        )


# --- What the session's own log says ------------------------------------------------------------


class _Turn:
    """What came of one message to the usher."""

    def __init__(self, ident: str | None, n: int | None) -> None:
        self.id, self.n = ident, n
        self.called: set[str] = set()  # the speakers the usher sent for
        self.papers = False  # whether the speaker due was handed the papers
        self.gave_up = False
        self.added: list[tuple[str, str]] = []  # whom the usher told more than it should, and what

    def why_no_speech(self) -> dict[str, Any]:
        """Who it was that did not do their part, and how."""
        assert self.n is not None
        seat, _ = chair.order()[self.n - 1]
        if self.gave_up:
            who, why = seat if self.papers else agents.USHER, "the service gave up on its turn"
        elif self.papers:
            who, why = seat, f"{seat} made no speech"
        elif seat in self.called:
            who, why = seat, f"{seat} did not ask for the floor"
        else:
            who, why = agents.USHER, f"{seat} was not called"
        return {"speech": self.n, "who": who, "why": why}


class _Call:
    """A speaker asking for the floor, and what it was told: None until it has been."""

    def __init__(self, ident: str, thread: str, nth: int, turn: _Turn | None) -> None:
        self.id, self.thread, self.nth, self.turn = ident, thread, nth, turn
        self.told: str | None = None
        self.paused = False  # whether the cap stopped its speaker at some point after it


class _Log:
    """The session's log, read from its start: who has a thread, who asked for the floor and
    what each was told, what the usher was asked, and whether the session is at rest."""

    def __init__(self) -> None:
        self.seats: dict[str, str] = {}  # each speaker's thread, in the order they started
        self.calls: list[_Call] = []
        self.turns: list[_Turn] = []
        self.rest: Any = None  # the event that brought the session to rest, while it rests
        self.ended = False
        self.gone: set[str] = set()  # the threads the service has ended
        # How often a thread was paused at the cap and has gone on since, or is about to.
        self.resumed: Counter[str] = Counter()
        self._paused: list[str] = []
        self.error = ""  # the service's own words for the last thing that went wrong
        self._seen: set[str] = set()
        self._speech_asked_for = {
            agents.ask(n, seat, attempt): n
            for n, (seat, _) in enumerate(chair.order(), start=1)
            for attempt in (1, 2)
        }

    def take(self, event: Any) -> None:
        ident = getattr(event, "id", None)
        if ident is None or ident in self._seen:
            return
        self._seen.add(ident)
        reads = getattr(self, "_" + event.type.replace(".", "_"), None)
        if reads is not None:
            reads(event)

    def holder(self, seat: str) -> str | None:
        """The thread that holds a seat: the first that was started for it."""
        return next((thread for thread, other in self.seats.items() if other == seat), None)

    def at_rest(self) -> bool:
        return self.rest is not None or not self.turns

    def was_asked_for(self, n: int) -> bool:
        return any(turn.n == n for turn in self.turns)

    def was_asked(self, n: int) -> None:
        """The usher has just been sent a message. The log will repeat it, with its id."""
        self.turns.append(_Turn(None, n))
        self.rest = None

    def _user_message(self, event: Any) -> None:
        n = self._speech_asked_for.get(_text_of(event))
        for turn in self.turns:
            if turn.id == event.id or (turn.id is None and turn.n == n):
                turn.id = event.id
                return
        self.turns.append(_Turn(event.id, n))
        self.rest = None

    def _session_thread_created(self, event: Any) -> None:
        self.seats[event.session_thread_id] = event.agent_name

    def _agent_thread_message_sent(self, event: Any) -> None:
        if self.turns and event.to_agent_name:
            self.turns[-1].called.add(event.to_agent_name)
            if not agents.is_the_word_passed(said := _whole_text_of(event)):
                self.turns[-1].added.append((event.to_agent_name, said))

    def _agent_custom_tool_use(self, event: Any) -> None:
        if event.session_thread_id is None:
            return
        nth = 1 + sum(call.thread == event.session_thread_id for call in self.calls)
        turn = self.turns[-1] if self.turns else None
        self.calls.append(_Call(event.id, event.session_thread_id, nth, turn))

    def _user_custom_tool_result(self, event: Any) -> None:
        for call in self.calls:
            if call.id == event.custom_tool_use_id:
                self.was_told(call, _text_of(event))

    def was_told(self, call: _Call, text: str) -> None:
        call.told = text
        if call.turn is not None and _is_the_papers(call):
            call.turn.papers = True

    def _session_status_running(self, event: Any) -> None:
        # Out of a rest at the cap every thread goes on. Otherwise one of them was told something,
        # and only that one runs.
        if self.rest is not None and self.rest.stop_reason.type == "budget_reached":
            self.resumed.update(self._paused)
            self._paused = []
        self.rest = None

    def _session_thread_status_idle(self, event: Any) -> None:
        if event.stop_reason.type == "budget_reached":
            self._paused.append(event.session_thread_id)
            for call in self.calls:
                call.paused |= call.thread == event.session_thread_id

    def _session_thread_status_terminated(self, event: Any) -> None:
        self.gone.add(event.session_thread_id)

    def _session_status_idle(self, event: Any) -> None:
        # One that waits for a tool is not at rest: the calls themselves say what is due.
        if event.stop_reason.type == "requires_action":
            return
        self.rest = event
        if self.turns and event.stop_reason.type == "retries_exhausted":
            self.turns[-1].gave_up = True

    def _session_error(self, event: Any) -> None:
        self.error = getattr(event.error, "message", None) or ""

    def _session_status_terminated(self, event: Any) -> None:
        self.ended = True

    _session_deleted = _session_status_terminated


_WAITS: dict[Callable[[], str], str] = {
    agents.wait: "it was not its turn",
    agents.already_spoken: "its speech was already made",
    agents.one_to_a_seat: "its seat was taken by another copy",
}


def _is_the_papers(call: _Call) -> bool:
    """Whether a call was met with the papers, and not with one of the three ways to wait."""
    return call.told is not None and all(call.told != says() for says in _WAITS)


def _text_of(event: Any) -> str:
    """The text of an event that has content: the first text block of a message sent from here,
    which is all such a message is told by."""
    return next((block.text for block in event.content or [] if block.type == "text"), "")


def _whole_text_of(event: Any) -> str:
    return "".join(block.text for block in event.content if block.type == "text")


# --- What a speaker's own log says --------------------------------------------------------------


class _Ear:
    """Listens to one speaker's thread for the speech that follows its `nth` call for the floor.

    A speaker is asked for one message and a short report, and now and then it writes more: a
    note before its speech, a word after it, or the speech once again in its report. So
    everything it writes until it rests is read, and the longest of it is the speech. What
    else there is, unless it only repeats the speech, is kept beside it. One that asked for the
    floor again has written more after that call, up to its `last`.
    """

    def __init__(self, nth: int, voice: "_Voice | None", last: int | None = None) -> None:
        self._nth, self._last, self._voice = nth, last or nth, voice
        self._calls = 0
        self._seen: set[str] = set()
        self._arriving: str | None = None  # the message whose preview this stream is giving
        self._begun = ""  # what has arrived of it
        self._shown = 0  # how much of that is on the screen: none while it may be only a report
        # All it has written with the floor, in order: where, and the event and its text.
        self._written: list[tuple[str, str, str]] = []
        self.reported = False  # whether it has told the usher that it is done
        self._before: str | None = None  # the speech as it was when the last request began
        self.declined = False  # whether the speech was refused, and not a request made after it
        self.stop: str | None = None  # why the speaker rests, once it does
        self.pauses = 0  # how often its thread was paused at the cap
        self.usage = dict.fromkeys(USAGE, 0)  # everything its thread has used

    @property
    def done(self) -> bool:
        """Whether nothing more of this speech can come."""
        return self._calls > self._last or (self._calls == self._last and self.stop is not None)

    @property
    def speech(self) -> str | None:
        """The longest it wrote: a message, unless its report says more than any of them."""
        return None if (chosen := self._longest()) is None else chosen[2]

    def _longest(self) -> tuple[str, str, str] | None:
        """Where the speech is. A report that is longer only because of a few words around a
        message it repeats is not the speech: its pointers may be missing."""
        said = [one for one in self._written if _bare(one[2])]
        longest = {
            kind: max(
                (one for one in said if one[0] == kind),
                key=lambda one: len(_bare(one[2])),
                default=None,
            )
            for kind in (MESSAGE, REPORT)
        }
        message, report = longest[MESSAGE], longest[REPORT]
        if message is None or report is None:
            return message or report
        own, told = _bare(message[2]), _bare(report[2])
        repeats = own in told and len(told) < 2 * len(own)
        return message if repeats or len(own) >= len(told) else report

    @property
    def beside(self) -> list[str]:
        """What else it wrote, each thing once."""
        kept: list[str] = []
        if self.speech is not None and not self.declined:
            for _, _, text in self._written:
                if not any(_says_no_more(text, than) for than in (self.speech, *kept)):
                    kept.append(text)
        return kept

    def take(self, event: Any) -> None:
        if event.type == "event_start":
            if self._listening() and event.event.type == "agent.message":
                self._arriving, self._begun, self._shown = event.event.id, "", 0
                self._voice.begins(event.event.id)
        elif event.type == "event_delta":
            if self._listening() and event.event_id == self._arriving:
                self._begun += event.delta.content.text
                if not _may_be_a_report(self._begun):
                    self._voice.says(self._begun[self._shown :])
                    self._shown = len(self._begun)
        elif event.id not in self._seen:
            self._seen.add(event.id)
            self._read(event)

    def _listening(self) -> bool:
        return self._voice is not None and self._has_the_floor()

    def _has_the_floor(self) -> bool:
        return not self.declined and self._nth <= self._calls <= self._last

    def _read(self, event: Any) -> None:
        if event.type == "agent.custom_tool_use":
            self._calls += 1
            self.stop = None
        elif event.type == "session.thread_status_running":
            self.stop = None
        elif event.type == "session.thread_status_idle":
            if event.stop_reason.type != "requires_action":
                self.stop = event.stop_reason.type
            if self.stop == "refusal" and self._has_the_floor():
                # It stands, whatever its speaker writes when it is called once more.
                self.declined = self.speech is None or self.speech != self._before
            self.pauses += event.stop_reason.type == "budget_reached"
        elif event.type == "session.thread_status_terminated":
            self.stop = "terminated"
        elif event.type == "span.model_request_start":
            self._before = self.speech
        elif event.type == "span.model_request_end":
            for name in USAGE:
                self.usage[name] += getattr(event.model_usage, name, None) or 0
        elif event.type in (MESSAGE, REPORT) and self._has_the_floor():
            self.reported |= event.type == REPORT
            text = _whole_text_of(event)
            if not _is_a_report(text):
                self._written.append((event.type, event.id, text))
                if event.type == MESSAGE and self._voice:
                    self._voice.ends(event.id, text)

    def close(self) -> None:
        """Show a speech that came only in the report."""
        chosen = self._longest()
        if chosen is not None and chosen[0] == REPORT and self._voice:
            self._voice.ends(*chosen[1:])


def _letters(text: str) -> str:
    return "".join(filter(str.isalnum, text.lower()))


def _bare(text: str) -> str:
    """The letters and figures of what was written, without its pointers and without the report
    it may begin or end with. Empty when it is no more than reports and pointers."""
    bare = _letters("".join(part for kind, part in parts_of(text) if kind == "words"))
    while ends := [report for report in _BARE_REPORTS if bare.endswith(report)]:
        bare = bare.removesuffix(ends[0])
    return _after_reports(bare)


def _after_reports(letters: str) -> str:
    while begins := [report for report in _BARE_REPORTS if letters.startswith(report)]:
        letters = letters.removeprefix(begins[0])
    return letters


def _is_a_report(text: str) -> bool:
    """Whether a text is one of the two reports, or both, and nothing more."""
    return not _bare(text) and all(kind == "words" for kind, _ in parts_of(text))


def _says_no_more(text: str, than: str) -> bool:
    """Whether a text has the same words as another, and no pointer that the other has not."""
    marks, others = (
        [part for kind, part in parts_of(one) if kind == "mark"] for one in (text, than)
    )
    return _bare(text) == _bare(than) and set(marks) <= set(others)


def _may_be_a_report(begun: str) -> bool:
    """Whether a message that has begun so may turn out to be no more than a report."""
    rest = _after_reports(_letters(begun))
    return any(report.startswith(rest) for report in _BARE_REPORTS)


class _Voice:
    """Prints what one speaker writes with the floor: what arrives of a message as it comes, and
    the rest from the log."""

    def __init__(self, out: TextIO, seat: str) -> None:
        self._out, self._seat = out, seat
        self._typist = printer.Typist(out, waiting_for=seat)
        self._reader = Reader()
        self._message: str | None = None
        self._said = ""
        self._ended: set[str] = set()  # the messages that are on the screen to their end
        self._goes_on = False  # whether the words on the screen are those of an earlier message

    def begins(self, message: str) -> None:
        if self._message not in (None, message) and self._said and not self._goes_on:
            self._start_over()
        self._message = message

    def says(self, piece: str) -> None:
        if self._goes_on and piece:
            self._typist.close()
            printer.goes_on(self._seat, self._out)
            self._start_anew()
        self._said += piece
        show(self._reader.take(piece), self._typist)

    def ends(self, message: str, text: str) -> None:
        """A whole message has come. A preview is its beginning, unless it was of another try."""
        if message in self._ended:
            return  # the connection was lost since, and the log read from its start
        self.begins(message)
        if not self._goes_on and not text.startswith(self._said):
            self._start_over()
        self.says(text if self._goes_on else text[len(self._said) :])
        show(self._reader.close(), self._typist)
        self._ended.add(message)
        self._goes_on = True

    def _start_over(self) -> None:
        self._typist.close()
        printer.broke_off(self._out)
        self._start_anew()

    def _start_anew(self) -> None:
        self._typist, self._reader, self._said = printer.Typist(self._out), Reader(), ""
        self._goes_on = False

    def close(self) -> None:
        self._typist.close()


# --- The sitting ---------------------------------------------------------------------------------


class _Sitting:
    """The steps of one hosted sitting, each of them taken from what the log says is due."""

    def __init__(self, client: Any, record: dict[str, Any], path: str | Path) -> None:
        # What is sent is never sent again blindly: the log is read first, to see if it arrived.
        self._sessions = client.beta.sessions
        self._send_once = client.with_options(max_retries=0).beta.sessions
        self._record, self._path = record, path
        self._part = record["hosted"]
        self._log = _Log()
        self._heard: set[str] = set()  # calls whose speaker was listened to, and made no speech
        self._lifted: str | None = None  # the rest at an old cap that a higher one put behind us
        self._asked = 0
        self._known: set[str] = set()
        self.cut_off = False  # whether the cap stopped the last speaker before it had reported

    @property
    def _id(self) -> str:
        return self._part["session"]

    def open(self, company: agents.Company | None) -> None:
        """Open the session, under its cap. Nothing runs, and nothing is spent, until the first
        message."""
        if company is None:
            raise ValueError("a new hosted sitting needs its agents")
        session = self._sessions.create(
            agent={"type": "agent", "id": company.usher, "version": company.version},
            environment_id=company.environment,
            budget=_budget(self._part["cap_cents"]),
            title=" ".join(f"The CBC: {self._record['motion']}".split())[:100],
            metadata={"cbc": "sitting", "cbc-started": self._record["started"]},
        )
        self._part["session"] = session.id
        save(self._record, self._path)

    def learn_cap(self) -> None:
        with _an_ended_session():
            self._keep_cap(self._sessions.retrieve(self._id))

    def _keep_cap(self, session: Any) -> None:
        if session.budget is None:
            raise ValueError("its cap was taken away, and no hosted sitting is held without one")
        self._part["cap_cents"] = int(session.budget.max_list_cost.amount)

    def raise_cap(self, cap: int) -> None:
        """Raise the cap Anthropic holds."""
        with _an_ended_session():
            self._sessions.update(self._id, budget=_budget(cap))
        self._part["cap_cents"] = cap
        save(self._record, self._path)
        self._leave_the_old_cap()

    def _leave_the_old_cap(self) -> None:
        """The cap is higher than it was when the session came to rest at it. Work that was
        stopped there goes on by itself, and where nothing was left to do the session says that it
        is idle, so it is given a moment to. Should it say nothing, that rest is behind us."""
        for _ in range(10):
            self._read_log()
            if not self._at_cap():
                return
            sleep(1)
        self._lifted = self._log.rest.id

    def bring_up_to_date(self) -> int:
        """Before a sitting is carried on: see the turn of its last speech to its end, and learn
        where the session stands. Returns how many of its speeches stand."""
        held = len(self._record["speeches"])
        if self._id is None:
            return held
        if self._raised_since():
            self._leave_the_old_cap()
        if held and self._may_have_gone_on(held):
            self._take_back(held)
            held -= 1
        self._until_over(held, None)
        if held:
            self._keep_count()
        return held

    def _may_have_gone_on(self, n: int) -> bool:
        """Whether the cap stopped a speaker in the turn of speech `n`, so that what is recorded
        may not be all of it. Once the next speech was asked for, it stands as it was handed on."""
        if any((turn.n or 0) > n for turn in self._log.turns):
            return False
        return any(call.paused for call in self._log.calls if call.turn and call.turn.n == n)

    def _take_back(self, n: int) -> None:
        """Have speech `n` heard again. Nothing is lost by it: the service's log holds it."""
        self._record["speeches"].pop()
        self._part["marks"].pop()
        self._keep_beside(n, [])

    def _raised_since(self) -> bool:
        """Whether the session rests at a cap that is higher by now: the request that raised it may
        have been carried out though its reply was lost. At its cap it has used all of it."""
        with _an_ended_session():
            self._read_log()
            if not self._at_cap():
                return False
            used = getattr(self._sessions.retrieve(self._id).usage, "list_cost", None)
        return used is not None and int(used.amount) < self._part["cap_cents"]

    def stopped_before(self, n: int) -> bool:
        """Whether the cap stops the sitting before speech `n`, with no part of it to be read."""
        return self._at_cap() and self._unheard(n) is None

    def make(self, n: int, voice: "_Voice") -> bool:
        """Have speech `n` made and recorded, and see its turn to the end. False at the cap."""
        self._asked = 0
        made = self._until_over(n, voice)
        self._keep_count(voice)
        return made

    def _at_cap(self) -> bool:
        rest = self._log.rest
        return (
            rest is not None
            and rest.stop_reason.type == "budget_reached"
            and rest.id != self._lifted
        )

    def _read_log(self) -> None:
        self._log = _Log()
        self._read_on()

    def _read_on(self) -> None:
        for event in self._sessions.events.list(self._id, limit=PAGE):
            self._take(event)

    def _take(self, event: Any) -> None:
        self._known.add(getattr(event, "id", "") or "")
        self._log.take(event)

    def _until_over(self, n: int, voice: "_Voice | None") -> bool:
        """Step after step, until the turn of speech `n` is over. A lost connection is opened
        again and the log read from its start, as long as something new keeps arriving."""
        losses = 0
        while True:
            known = len(self._known)
            try:
                with _an_ended_session(), self._stream() as arriving:
                    self._read_log()
                    while (over := self._step(n, voice)) is None:
                        self._take(_next(arriving))
                    return over
            except (anthropic.APIError, httpx2.RequestError, _Lost) as error:
                if not _may_pass(error):
                    raise
                losses = losses + 1 if len(self._known) == known else 1
                if losses > len(PAUSES):
                    raise _reason(error) from error
                sleep(PAUSES[losses - 1])

    @contextlib.contextmanager
    def _stream(self) -> Iterator[Iterator[Any]]:
        with self._sessions.events.stream(self._id, timeout=QUIET) as stream:
            yield iter(stream)

    def _step(self, n: int, voice: "_Voice | None") -> bool | None:
        """Everything that can be done now for speech `n`. True when its turn is over, False when
        the cap has stopped it, and None when there is nothing to do but wait."""
        log = self._log
        while True:
            made = len(self._record["speeches"]) >= n
            if made and (n == 0 or any((turn.n or 0) > n for turn in log.turns)):
                return True
            waiting = next((call for call in log.calls if call.told is None), None)
            if waiting is not None:
                refused = self._refused(waiting, n, made)
                if refused is not None:
                    self._tell(waiting, [refused])
                    continue
            # One that had its papers is listened to first: the call that waits may be its second.
            due = (None if made else self._unheard(n)) or waiting
            if due is not None:
                self._hear(due, n, voice)
                continue
            if log.ended:
                self._end("the session has ended")
            if not made and log.holder(seat := chair.order()[n - 1][0]) in log.gone:
                self._end(f"Anthropic's side has ended the thread of {seat}")
            if not log.at_rest():
                return None
            if made:
                if n < len(chair.order()) or self._rest_lasts():
                    return True
                continue
            if self._at_cap():
                return False
            if log.was_asked_for(n) and not self._rest_lasts():
                continue
            if not self._hear_out(n, voice):
                self._ask(n)

    def _end(self, why: str) -> NoReturn:
        """No more can come of this sitting: keep the last count of it, and say why."""
        self._keep_count()
        raise Ended(why)

    def _rest_lasts(self) -> bool:
        """Whether the session is still at the same rest after a moment."""
        rest = self._log.rest
        sleep(LASTS)
        self._read_on()
        return self._log.rest is rest

    def _refused(self, call: _Call, n: int, made: bool) -> str | None:
        """What a speaker is told that may not have the floor, or None for the one whose turn
        it is."""
        seat = self._seat_of(call.thread)
        if call.thread != self._log.holder(seat):
            return agents.one_to_a_seat()
        if n == 0 or seat != chair.order()[n - 1][0]:
            return agents.wait()
        return agents.already_spoken() if made else None

    def _seat_of(self, thread: str) -> str:
        if thread not in self._log.seats:
            found = self._sessions.threads.retrieve(thread, session_id=self._id)
            self._log.seats[thread] = found.agent.name
        return self._log.seats[thread]

    def _unheard(self, n: int) -> _Call | None:
        """A call for speech `n` that was met with the papers, and whose speaker has not been
        listened to yet: the speech may be in its log already."""
        return next(
            (
                call
                for call in self._log.calls
                if call.turn is not None
                and call.turn.n == n
                and _is_the_papers(call)
                and call.id not in self._heard
            ),
            None,
        )

    def _ask(self, n: int) -> None:
        """Ask the usher to call the speaker due, in other words when it was asked before."""
        tried = [turn for turn in self._log.turns if turn.n == n]
        if self._asked == TRIES:
            why = tried[-1].why_no_speech()["why"]
            if tried[-1].gave_up and self._log.error:
                why += f", in its own words: {self._log.error.rstrip('.')}"
            self._keep_count()
            raise NotMade(f"speech {n} was asked for {TRIES} times, and at the last {why}")
        seat, _ = chair.order()[n - 1]
        text = agents.ask(n, seat, 1 if not tried else 2)
        sent = {"type": "user.message", "content": [{"type": "text", "text": text}]}
        try:
            self._send_once.events.send(self._id, events=[sent])
        except anthropic.BadRequestError as error:
            # Something has happened since the log was read, such as the cap being reached.
            raise _Lost from error
        self._asked += 1
        self._log.was_asked(n)

    def _tell(self, call: _Call, texts: list[str]) -> None:
        """Reply to a call for the floor."""
        reply = {
            "type": "user.custom_tool_result",
            "custom_tool_use_id": call.id,
            "content": [{"type": "text", "text": text} for text in texts],
        }
        try:
            self._send_once.events.send(self._id, events=[reply])
        except anthropic.BadRequestError as error:
            # Sent before, by a request whose own reply was lost: the log will say so.
            raise _Lost from error
        self._log.was_told(call, texts[0])

    def _hear(self, call: _Call, n: int, voice: "_Voice | None") -> None:
        """Hand the speaker its papers, if it has not had them, and listen until it rests."""
        ear = _Ear(call.nth, voice)
        threads = self._sessions.threads.events
        with threads.stream(
            call.thread, session_id=self._id, event_deltas=PREVIEWS, timeout=QUIET
        ) as stream:
            arriving = iter(stream)
            if call.told is None:
                # Where it has made no speech, and all since its turn were declined, there is only
                # the call.
                self._tell(call, [text for text in papers_for(self._record, n) if text])
            for event in threads.list(call.thread, session_id=self._id, limit=PAGE):
                self._known.add(event.id)
                ear.take(event)
            while not ear.done or self._goes_on(call, ear):
                event = _next(arriving)
                self._known.add(getattr(event, "id", None) or repr(event))
                ear.take(event)
        ear.close()
        if not self._keep_what_was_heard(n, ear):
            self._heard.add(call.id)

    def _keep_what_was_heard(self, n: int, ear: _Ear) -> bool:
        """Record speech `n`, if it was made or declined. Returns whether it was."""
        self.cut_off = ear.stop == "budget_reached" and not ear.reported
        if not (ear.declined or ear.speech):
            return False
        self._record_speech(n, ear)
        return True

    def _goes_on(self, call: _Call, ear: _Ear) -> bool:
        """Whether a speaker paused at the cap is about to go on, because the cap was raised
        since: its own log may be a moment behind the session's."""
        if ear.stop != "budget_reached":
            return False
        self._read_on()
        if self._at_cap():
            return False
        rest = self._log.rest
        return self._log.resumed[call.thread] >= ear.pauses or (
            rest is not None and rest.id == self._lifted
        )

    def _record_speech(self, n: int, ear: _Ear) -> None:
        seat, round_name = chair.order()[n - 1]
        declined = ear.declined
        said, marks = ([], []) if declined else segments(ear.speech or "", self._record, n)
        self._record["speeches"].append(
            {
                "n": n,
                "seat": seat,
                "round": round_name,
                "model": self._record["settings"]["model"],
                "stop_reason": "refusal" if declined else "end_turn",
                "state": "declined" if declined else "delivered",
                "segments": said,
                "sentences": split("".join(part["text"] for part in said)),
                "usage": self._since_it_last_spoke(n, ear.usage),
            }
        )
        self._part["marks"].append(marks)
        self._keep_beside(n, ear.beside)
        save(self._record, self._path)

    def _keep_beside(self, n: int, texts: list[str]) -> None:
        """Keep what was written beside speech `n`. A record begun before such words were kept
        goes without: it could not say it of every speech."""
        if "beside" in self._part:
            seat, _ = chair.order()[n - 1]
            self._part["beside"] = [one for one in self._part["beside"] if one["speech"] != n] + [
                {"speech": n, "who": seat, "said": text} for text in texts
            ]

    def _since_it_last_spoke(self, n: int, used: dict[str, int]) -> dict[str, int]:
        """What a speaker's thread has used in all, less what its earlier speeches hold."""
        seat, _ = chair.order()[n - 1]
        earlier = [one for one in self._record["speeches"][: n - 1] if one["seat"] == seat]
        return {name: used[name] - sum(one["usage"][name] for one in earlier) for name in USAGE}

    def _keep_count(self, voice: "_Voice | None" = None) -> None:
        """Keep what the service has counted so far, and what its log says of the order."""
        session = self._sessions.retrieve(self._id)
        self._keep_cap(session)
        usage, part = session.usage, self._part
        cost = getattr(usage, "list_cost", None)
        part["cost_cents"] = None if cost is None else int(cost.amount)
        part["active_seconds"] = getattr(usage, "active_seconds", None)
        part["usage"] = _all_used(usage)
        turns = [turn for turn in self._log.turns if turn.n is not None]
        part["asked_again"] = [
            self._why_asked_again(turn, turns)
            for turn, after in zip(turns, turns[1:], strict=False)
            if turn.n == after.n
        ]
        part["told_to_wait"] = [
            {"speech": call.turn.n, "who": self._seat_of(call.thread), "why": why}
            for call in self._log.calls
            for says, why in _WAITS.items()
            if call.told == says() and call.turn is not None and call.turn.n is not None
        ]
        part["usher_added"] = [
            {"speech": turn.n, "to": seat, "said": said}
            for turn in turns
            for seat, said in turn.added
        ]
        if self._record["speeches"]:
            self._hear_out(len(self._record["speeches"]), voice)
        save(self._record, self._path)

    def _why_asked_again(self, turn: _Turn, turns: list[_Turn]) -> dict[str, Any]:
        """Why a speech was asked for once more after this turn. If it is in the record, and its
        speaker was handed the papers in no later turn, all that is sure is that it came later."""
        why = turn.why_no_speech()
        handed = [one for one in turns if one.n == turn.n and one.papers]
        if handed[-1:] == [turn] and why["speech"] <= len(self._record["speeches"]):
            why["why"] = "its speech had not come yet"
        return why

    def _hear_out(self, n: int, voice: "_Voice | None") -> bool:
        """Read all that the speaker of speech `n` wrote once more, now that its turn is over:
        called again, it may have written or used more after it was listened to. A speech that
        was handed on stands as it is. Returns whether there is one."""
        holder = self._log.holder(chair.order()[n - 1][0])
        calls = [call for call in self._log.calls if call.thread == holder]
        handed = next((call for call in reversed(calls) if _is_the_papers(call)), None)
        made = len(self._record["speeches"]) >= n
        # Papers that led to a speech were handed for that one, which may be an earlier one.
        if handed is None or not (made or handed.id in self._heard):
            return made
        ear = _Ear(handed.nth, voice, calls[-1].nth)
        for event in self._sessions.threads.events.list(holder, session_id=self._id, limit=PAGE):
            ear.take(event)
        ear.close()
        if made:
            last = self._record["speeches"][-1]
            handed_on = any((turn.n or 0) > n for turn in self._log.turns)
            if handed_on or not (ear.declined or ear.speech):
                last["usage"] = self._since_it_last_spoke(n, ear.usage)
                return True
            self._take_back(n)
        return self._keep_what_was_heard(n, ear)


def _may_pass(error: Exception) -> bool:
    """Whether an error is worth another try. One that came inside a stream has the status of
    the stream itself, which began well."""
    if not isinstance(error, anthropic.APIStatusError):
        return True
    return error.status_code in (200, 429) or error.status_code >= 500


def _reason(error: Exception) -> Exception:
    """What to raise when the last try has failed too: the service's own words, if it gave any."""
    for one in (error, error.__cause__):
        if isinstance(one, anthropic.APIStatusError):
            return one
    return ReplyLost("the hosted service could not be reached")


def _next(arriving: Iterator[Any]) -> Any:
    """The next event of a stream. One that ends is a connection lost: a session's never does."""
    for event in arriving:
        return event
    raise _Lost


@contextlib.contextmanager
def _an_ended_session() -> Iterator[None]:
    try:
        yield
    except anthropic.NotFoundError as error:
        raise Ended("Anthropic no longer has this session") from error


def _budget(cents: int) -> dict[str, Any]:
    return {"type": "limit", "max_list_cost": {"amount": str(cents), "currency": "USD"}}


def _all_used(usage: Any) -> dict[str, int]:
    """The tokens of a whole session, under the names a speech's are kept by."""
    written = getattr(usage, "cache_creation", None)
    return {
        "input_tokens": usage.input_tokens or 0,
        "output_tokens": usage.output_tokens or 0,
        "cache_creation_input_tokens": sum(
            getattr(written, name, None) or 0
            for name in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")
        ),
        "cache_read_input_tokens": usage.cache_read_input_tokens or 0,
    }
