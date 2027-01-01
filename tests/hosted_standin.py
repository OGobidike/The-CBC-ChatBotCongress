"""A stand-in for Claude Managed Agents, served over HTTP on 127.0.0.1.

It keeps environments, agents and sessions, and plays the agents by a script, so the real
anthropic SDK builds its real requests, sends them over a real socket and reads the streams
this server writes. No key, no network beyond this computer, no cost.

What it does follows the managed-agents pages of the claude-api reference notes:

- Every request needs the header anthropic-beta: managed-agents-2026-04-01.
- A session has a log of its own (its primary thread, here the usher's) and one log to each
  child thread. A child's calls of a custom tool and its changes of status are posted to the
  session's log too, with the child's thread id; its words are not.
- A call of a custom tool leaves the session idle with stop_reason requires_action until the
  result comes, and the result is routed by the id of the call.
- A stream gives only what happens after it is opened. Previews (event_start, event_delta)
  go only to a stream of that very thread that asked for them, and are never kept.
- The budget is checked before each request to a model. At the cap the thread goes idle with
  budget_reached, then comes session.usage, then the session's own idle. A new message is then
  a 400, and only a larger budget lets the work go on.
- A block of text with nothing in it is a 400, as it is in the Messages API.

Three things the notes leave open are switches here, so that the tests hold either way: whether
a result is also kept in the child's own log (`echo`), whether a call has the same id in both
logs (`one_id`), and whether the session is idle for a moment between two agents' work (`lulls`).
A session whose cap is raised when nothing was waiting says that it is idle, and no longer at its
cap; `silent` is a service that says nothing then.
Once a cap is raised, `slow` is how long the session takes to start again, and `late` how long
after that the log of a thread says so.

Run as a program it serves until stopped, for a rehearsal by hand.
"""

import argparse
import contextlib
import itertools
import json
import queue
import re
import signal
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from judge_standin import pieces

BETA = "managed-agents-2026-04-01"
WHEN = "2027-01-02T10:00:00Z"
CALLED = re.compile(r"The Chair calls (\w+) for the (\w+)\.")
LINE = re.compile(r"^([0-9]+)\.([0-9]+) (.*)$", re.MULTILINE)


# --- What the agents do -----------------------------------------------------------------------


def a_speech(papers):
    """The speech a speaker makes from its papers unless a script says otherwise: one sentence
    of its own, then a pointer at the first sentence of every paper it was just handed."""
    seat, round_name = CALLED.search(papers).groups()
    said = [f"This is the {round_name} of {seat}."]
    for paper, number, sentence in LINE.findall(papers):
        if number == "1":
            words = " ".join(sentence.split()[:5])
            said.append(f'I have read paper {paper}. [[{paper}.1 "{words}"]]')
    return " ".join(said)


def call(seat, **speaker):
    """The usher sends for a seat, whose speaker then does as the keywords say:

    told: what the usher says to it, if not the words it was given.
    copy: a second agent is started for the seat, in a thread of its own.
    dies: its thread is ended by the service before it does anything. dies_after: it is ended
    once the speaker has reported.
    preface: words written before the floor is asked for.
    floor: how many times it asks for the floor before it speaks (1; 0 is never).
    speech: its text, or a function of the papers, or None for no speech at all.
    by_report: the speech is only in its report to the usher, never a message of its own.
    after: another message after the speech. again: it asks for the floor once more.
    refuse: the model declines, and says nothing. refused_later: the speech is whole, and the
    request after it is refused. refused_halfway: part of the speech came, and the rest is refused.
    preview: other words than the speech's own are shown while it arrives.
    broken: the first try stops part of the way through.
    shed: how many pieces of the preview are sent before the rest is held back.
    """
    return {"seat": seat, **speaker}


def as_told(turn, text):
    """What the usher does unless a script says otherwise: it sends for the seat named."""
    return [call(re.search(r"\b(Broad|Cicero|Omnibus)\b", text).group(1))]


class Paused(Exception):
    """The server is closing, so a script that waits is let go."""


class _Thread:
    def __init__(self, ident, agent, parent):
        self.id, self.agent, self.parent = ident, agent, parent
        self.log = []


class _Session:
    def __init__(self, api, body, agent):
        self.api, self.id = api, api.name("sesn")
        self.agent, self.budget, self.body = agent, body.get("budget"), body
        self.primary = _Thread(api.name("sthr"), agent, None)
        self.threads = [self.primary]
        self.status, self.stop = "idle", None
        self.requests, self.turns, self.received = 0, 0, 0
        self.usage = {"input_tokens": 0, "output_tokens": 0}
        self.results, self.waiting = {}, []
        self.messages = queue.Queue()
        self.changed = threading.Condition()
        self.listeners = []  # (thread, previews asked for, queue)
        self.lulled, self.go, self.paused = False, False, False
        threading.Thread(target=self._work, daemon=True).start()

    # --- the logs and the streams

    def post(self, thread, kind, *, preview=False, **fields):
        event = {"type": kind, **fields}
        if not preview:
            event = {"id": self.api.name("sevt"), "processed_at": WHEN, **event}
        with self.changed:
            if not preview:
                thread.log.append(event)
            for owner, previews, feed in self.listeners:
                if owner is thread and (previews or not preview):
                    feed.put(event)
        return event

    def both(self, thread, kind, **fields):
        """An event of a child thread that the session's own log is given too."""
        fields |= {"session_thread_id": thread.id, "agent_name": thread.agent["name"]}
        self.post(thread, kind, **fields)
        if thread is not self.primary:
            self.post(self.primary, kind, **fields)

    def listen(self, thread, previews):
        feed = queue.Queue()
        with self.changed:
            self.listeners.append((thread, previews, feed))
        return feed

    def cents(self):
        return self.requests * self.api.cents_a_request

    def totals(self):
        return self.usage | {
            "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0},
            "cache_read_input_tokens": 0,
            "list_cost": {"amount": str(round(self.cents())), "currency": "USD"},
            "active_seconds": float(self.requests),
        }

    # --- the work

    def _work(self):
        with contextlib.suppress(Paused):
            while True:
                text = self._next_message()
                self._run()
                self.turns += 1
                script = self.api.usher
                moves = script[self.turns - 1] if self.turns <= len(script) else as_told
                moves = moves(self.turns, text) if callable(moves) else moves
                if moves == "gives up":
                    self.post(self.primary, "session.error", error=self.api.error)
                    self._rest({"type": "retries_exhausted"})
                    continue
                if moves == "hangs":
                    self._wait(lambda: False)
                if moves == "ends":
                    self.status = "terminated"
                    self.post(self.primary, "session.status_terminated")
                    return
                for move in moves:
                    self._request(self.primary)
                    self._speaker(move)
                self._request(self.primary)
                self.post(self.primary, "agent.message", content=[_text("Done")])
                self._rest({"type": "end_turn"})

    def _next_message(self):
        while True:
            with contextlib.suppress(queue.Empty):
                return self.messages.get(timeout=0.05)
            self.api.check_open()

    def _run(self):
        self.status, self.stop = "running", None
        self.post(self.primary, "session.status_running")

    def _rest(self, stop):
        # At the cap, or past it, the session says so however its last turn ended.
        if self._at_cap():
            stop = {"type": "budget_reached"}
            self.post(self.primary, "session.usage", usage=self.totals(), budget=self.budget)
        self.status, self.stop = "idle", stop
        self.post(self.primary, "session.status_idle", stop_reason=stop)

    def _lull(self):
        """Between two agents' work the session is idle, until `wake` or a message ends it."""
        if self.api.lulls:
            self.lulled = True
            self._rest({"type": "end_turn"})
            self._wait(lambda: self.go or not self.messages.empty())
            self._run()
            self.lulled = self.go = False

    def wake(self):
        """Let a moment pass: whatever was about to start has started when this comes back."""
        self.go = self.lulled
        self._wait(lambda: not self.lulled and self.turns == self.received)

    def _at_cap(self):
        cap = self.budget and int(self.budget["max_list_cost"]["amount"])
        return cap is not None and self.cents() >= cap

    def _request(self, thread, *, is_error=False, during=None):
        """One request to the model, with the cap checked before it."""
        if self._at_cap():
            stop = {"type": "budget_reached"}
            self.both(thread, "session.thread_status_idle", stop_reason=stop)
            self.paused = True
            self._rest(stop)
            self._wait(lambda: not self._at_cap())
            self.paused = False
            time.sleep(self.api.slow)
            self._run()
            time.sleep(self.api.late)
            self.both(thread, "session.thread_status_running")
        begun = self.post(thread, "span.model_request_start")
        if during:
            during()
        self.requests += 1
        spent = {"input_tokens": 1_000, "output_tokens": 100}
        for name, count in spent.items():
            self.usage[name] += count
        spent |= {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
        self.post(
            thread,
            "span.model_request_end",
            model_request_start_id=begun["id"],
            model_usage=spent,
            is_error=is_error,
        )

    def _wait(self, ready):
        while True:
            with self.changed:
                if ready() or self.changed.wait(0.05) and ready():
                    return
            self.api.check_open()

    def _speaker(self, move):
        seat = move["seat"]
        theirs = [thread for thread in self.threads if thread.agent["name"] == seat]
        if move.get("copy") or not theirs:
            agent = next(a for a in self.api.agents.values() if a["name"] == seat)
            thread = _Thread(self.api.name("sthr"), agent, self.primary.id)
            self.threads.append(thread)
            self.post(
                self.primary,
                "session.thread_created",
                session_thread_id=thread.id,
                agent_name=seat,
            )
        else:
            thread = theirs[0]
        asked = [_text(move.get("told", "Take the floor."))]
        to = {"to_session_thread_id": thread.id, "to_agent_name": seat}
        self.post(self.primary, "agent.thread_message_sent", content=asked, **to)
        origin = {"from_session_thread_id": self.primary.id}
        self.post(thread, "agent.thread_message_received", content=asked, **origin)
        if move.get("dies"):
            self.both(thread, "session.thread_status_terminated")
            return
        self._lull()
        self.both(thread, "session.thread_status_running")
        if move.get("preface"):
            self._request(thread, during=lambda: self._message(thread, move["preface"]))
        papers = ""
        for _ in range(move.get("floor", 1)):
            papers = self._floor(thread)
        report = "I have spoken."
        if move.get("refuse"):
            self._request(thread)
            self._finish(thread, None, {"type": "refusal"})
            return
        speech = move.get("speech", a_speech)
        if callable(speech):
            speech = speech(papers) if CALLED.search(papers) else None
            report = "I have spoken." if speech else "I am waiting."
        if move.get("by_report"):
            speech, report = None, speech
        if move.get("refused_halfway"):
            part = speech[: len(speech) // 2]
            self._request(thread, during=lambda: self._message(thread, part))
            self._finish(thread, None, {"type": "refusal"})
            return
        if speech is not None:
            if move.get("broken"):
                part = speech[: len(speech) // 2]
                show = self._preview
                self._request(thread, is_error=True, during=lambda: show(thread, part, None))
            shown = move.get("preview", speech), move.get("shed")
            self._request(thread, during=lambda: self._message(thread, speech, *shown))
        if move.get("after"):
            self._request(thread, during=lambda: self._message(thread, move["after"]))
        if move.get("again"):
            self._floor(thread)
        self._request(thread)
        if move.get("refused_later"):
            self._finish(thread, None, {"type": "refusal"})
            return
        self._finish(thread, report, {"type": "end_turn"})
        if move.get("dies_after"):
            self.both(thread, "session.thread_status_terminated")

    def _finish(self, thread, report, stop):
        if report is not None:
            said = {"content": [_text(report)]}
            self.post(
                thread, "agent.thread_message_sent", to_session_thread_id=self.primary.id, **said
            )
            origin = {"from_session_thread_id": thread.id, "from_agent_name": thread.agent["name"]}
            self.post(self.primary, "agent.thread_message_received", **said, **origin)
        self.both(thread, "session.thread_status_idle", stop_reason=stop)
        self._lull()

    def _floor(self, thread):
        """The speaker asks for the floor and waits. Returns the text it is handed."""
        self._request(thread)
        asked = {"name": "take_the_floor", "input": {}}
        own = self.post(thread, "agent.custom_tool_use", **asked)
        kept = {"id": own["id"]} if self.api.one_id else {}
        ident = self._cross_post(asked | {"session_thread_id": thread.id}, kept)
        with self.changed:
            self.waiting.append(ident)
        stop = {"type": "requires_action", "event_ids": [ident]}
        self.both(thread, "session.thread_status_idle", stop_reason=stop)
        self.status, self.stop = "idle", stop
        self.post(self.primary, "session.status_idle", stop_reason=stop)
        self._wait(lambda: ident in self.results)
        result = self.results[ident]
        echo = {"custom_tool_use_id": ident, "content": result["content"]}
        self.post(self.primary, "user.custom_tool_result", session_thread_id=thread.id, **echo)
        if self.api.echo:
            self.post(thread, "user.custom_tool_result", **echo)
        self._run()
        self.both(thread, "session.thread_status_running")
        return "\n".join(block["text"] for block in result["content"])

    def _cross_post(self, fields, kept):
        event = {"type": "agent.custom_tool_use", "processed_at": WHEN, **fields}
        event["id"] = kept.get("id") or self.api.name("sevt")
        with self.changed:
            self.primary.log.append(event)
            for owner, _, feed in self.listeners:
                if owner is self.primary:
                    feed.put(event)
        return event["id"]

    def _message(self, thread, text, shown=None, shed=None):
        ident = self._preview(thread, shown or text, shed)
        event = {"id": ident, "processed_at": WHEN, "type": "agent.message"}
        event["content"] = [_text(text)]
        with self.changed:
            thread.log.append(event)
            for owner, _, feed in self.listeners:
                if owner is thread:
                    feed.put(event)

    def _preview(self, thread, text, shed):
        ident = self.api.name("sevt")
        begun = {"type": "agent.message", "id": ident}
        self.post(thread, "event_start", preview=True, event=begun)
        for piece in pieces(text)[:shed]:
            delta = {"type": "content_delta", "index": 0, "content": _text(piece)}
            self.post(thread, "event_delta", preview=True, event_id=ident, delta=delta)
            if self.api.pause:
                time.sleep(self.api.pause)
        return ident


def _text(words):
    return {"type": "text", "text": words}


# --- The server -------------------------------------------------------------------------------


class _Refused(Exception):
    def __init__(self, status, kind, message):
        super().__init__(message)
        self.status, self.kind, self.message = status, kind, message


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True  # a small reply is not held back to be sent with the next
    wbufsize = -1  # the head of a reply and its body leave together

    def log_message(self, *args):  # the test's own screen is what is checked, not this one
        pass

    def do_GET(self):
        self._serve(None)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        self._serve(json.loads(raw) if raw else {})

    def _serve(self, body):
        api = self.server.api
        url = urlsplit(self.path)
        try:
            api.keep(self.command, url, self.headers, body)
            if BETA not in (self.headers.get("anthropic-beta") or ""):
                raise _Refused(404, "not_found_error", "Not found")
            given = api.route(self.command, url.path.split("/")[2:], parse_qs(url.query), body)
        except _Refused as refused:
            error = {"type": refused.kind, "message": refused.message}
            return self._json(refused.status, {"type": "error", "error": error})
        except ConnectionError:  # a test's own way to lose a reply on its way back
            self.close_connection = True
            return self.connection.shutdown(socket.SHUT_RDWR)
        if isinstance(given, tuple):
            return self._stream(*given)
        return self._json(200, given)

    def _json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()

    def _stream(self, feed, cut):
        """A stream, until the client leaves or `cut` events have been sent."""
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        self.wfile.flush()
        sent = 0
        if cut == "error":
            error = {"type": "overloaded_error", "message": "Overloaded"}
            self._send({"type": "error", "error": error})
            cut = 0
        with contextlib.suppress(OSError, Paused):
            while cut is None or sent < cut:
                try:
                    event = feed.get(timeout=0.05)
                except queue.Empty:
                    self.server.api.check_open()
                    continue
                self._send(event)
                sent += 1
        self.close_connection = True
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)

    def _send(self, event):
        data = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        """A client that leaves in the middle of a stream is part of what is tested."""


class HostedAPI:
    """The server. `usher` is its script: one entry to each message the usher is sent: a list of
    calls, "gives up", "hangs", "ends", or a function of the turn and the text that returns one.
    Past its end the usher does as it is told.

    `cuts` names, for each stream opened ("session" or "thread"), after how many events the
    connection is lost, or "error" for an error in place of the first; past the end of a list it
    never is."""

    def __init__(
        self,
        *usher,
        cents_a_request=0.1,
        echo=True,
        one_id=True,
        lulls=False,
        pause=0.0,
        slow=0.0,
        late=0.0,
        silent=False,
        cuts=None,
    ):
        self.usher, self.cents_a_request = usher, cents_a_request
        self.echo, self.one_id, self.lulls, self.pause = echo, one_id, lulls, pause
        self.slow, self.late, self.silent = slow, late, silent
        self.cuts = {kind: list(after) for kind, after in (cuts or {}).items()}
        self.error = {
            "type": "model_overloaded_error",
            "message": "Overloaded",
            "retry_status": {"type": "exhausted"},
        }
        self.requests, self.refuse = [], {}
        self.environments, self.agents, self.sessions = {}, {}, {}
        self._names = itertools.count(1)
        self._open = True
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.api = self

    def __enter__(self):
        serve = {"poll_interval": 0.02}
        threading.Thread(target=self._server.serve_forever, kwargs=serve, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._open = False
        self._server.shutdown()
        self._server.server_close()

    @property
    def address(self):
        return self._server.server_address[:2]

    @property
    def url(self):
        return "http://{}:{}".format(*self.address)

    def check_open(self):
        if not self._open:
            raise Paused

    def name(self, kind):
        return f"{kind}_{next(self._names):06d}"

    def keep(self, method, url, headers, body):
        self.requests.append({"method": method, "path": url.path, "body": body})
        refused = self.refuse.pop((method, url.path), None) or self.refuse.pop(method, None)
        if refused:
            raise _Refused(*refused)

    def sent(self, method, ending):
        """The bodies of the requests made with this method to paths with this ending."""
        return [
            kept["body"]
            for kept in self.requests
            if kept["method"] == method and kept["path"].endswith(ending)
        ]

    def route(self, method, parts, query, body):
        kind, *rest = parts
        if kind in ("environments", "agents"):
            kept = self.environments if kind == "environments" else self.agents
            return self._stored(kind, kept, method, rest, query, body)
        if kind != "sessions":
            raise _Refused(404, "not_found_error", "Not found")
        if not rest:
            return self._new_session(body)
        session = self._found(self.sessions, rest[0])
        return self._in_session(session, method, rest[1:], query, body)

    def _found(self, kept, ident):
        if ident not in kept:
            raise _Refused(404, "not_found_error", f"{ident} was not found")
        return kept[ident]

    def _stored(self, kind, kept, method, rest, query, body):
        if method == "GET" and not rest:
            return _page([one for one in kept.values() if not one["archived_at"]], query, 20)
        if method == "GET":
            return self._found(kept, rest[0])
        if not rest:
            ident = self.name("env" if kind == "environments" else "agent")
            kept[ident] = _filled(kind, body) | {"id": ident, "version": 1}
            return kept[ident]
        one = self._found(kept, rest[0])
        if body.get("version") not in (None, one["version"]):
            raise _Refused(409, "invalid_request_error", "the version is not the current one")
        changed = {name: value for name, value in body.items() if name != "version"}
        if "model" in changed:
            changed["model"] = _whole_model(changed["model"])
        if any(one.get(name) != value for name, value in changed.items()):
            one |= changed | {"version": one["version"] + 1}
        return one

    def _new_session(self, body):
        agent = body["agent"]
        ident = agent if isinstance(agent, str) else agent["id"]
        self._found(self.environments, body["environment_id"])
        session = _Session(self, body, self._found(self.agents, ident))
        self.sessions[session.id] = session
        return _shown(session)

    def _in_session(self, session, method, rest, query, body):
        if not rest and method == "GET":
            return _shown(session)
        if not rest:
            nothing_waits = session.stop == {"type": "budget_reached"} and not session.paused
            with session.changed:
                session.budget = body["budget"]
                session.changed.notify_all()
            if nothing_waits and not self.silent:
                session._rest({"type": "end_turn"})
            return _shown(session)
        previews = "agent.message" in query.get("event_deltas[]", [])
        if rest == ["events", "stream"]:
            return session.listen(session.primary, previews), self._cut("session")
        if rest == ["events"] and method == "GET":
            return _page(session.primary.log, query, 20)
        if rest == ["events"]:
            return {"data": [self._event(session, event) for event in body["events"]]}
        threads = {thread.id: thread for thread in session.threads}
        if rest == ["threads"]:
            return _page([_thread_shown(session, t) for t in session.threads], query, 20)
        thread = self._found(threads, rest[1])
        if rest[2:] == ["stream"]:
            return session.listen(thread, previews), self._cut("thread")
        if rest[2:] == ["events"]:
            return _page(thread.log, query, 20)
        raise _Refused(404, "not_found_error", "Not found")

    def _cut(self, kind):
        after = self.cuts.get(kind)
        return after.pop(0) if after else None

    def _event(self, session, event):
        if not all(block["text"] for block in event.get("content", [])):
            raise _Refused(400, "invalid_request_error", "text content blocks must be non-empty")
        if event["type"] == "user.custom_tool_result":
            with session.changed:
                if event["custom_tool_use_id"] not in session.waiting:
                    raise _Refused(400, "invalid_request_error", "no such call is waiting")
                session.waiting.remove(event["custom_tool_use_id"])
                session.results[event["custom_tool_use_id"]] = event
                session.changed.notify_all()
            return event
        if event["type"] == "user.interrupt":
            return event
        if session.status == "terminated":
            raise _Refused(400, "invalid_request_error", "the session has ended")
        waits = session.stop and session.stop["type"] == "requires_action"
        if waits or (session.stop and session._at_cap()):
            raise _Refused(400, "invalid_request_error", "only settle events are accepted now")
        kept = session.post(session.primary, "user.message", content=event["content"])
        session.status = "running"
        session.received += 1
        session.messages.put(event["content"][0]["text"])
        return kept


def _filled(kind, body):
    """A stored object, with the fields the service fills in by itself."""
    if kind == "environments":
        return {"type": "environment", "created_at": WHEN, "updated_at": WHEN} | {
            "archived_at": None,
            "description": None,
            "metadata": {},
            **body,
        }
    return {
        "type": "agent",
        "created_at": WHEN,
        "updated_at": WHEN,
        "archived_at": None,
        "description": None,
        "metadata": {},
        "mcp_servers": [],
        "skills": [],
        "tools": [],
        "multiagent": None,
        "execution_identity": {"type": "service_account"},
        **body,
        "model": _whole_model(body["model"]),
    }


def _whole_model(model):
    """A model as the service gives it back: an object, with the effort as an object in it."""
    whole = {"id": model} if isinstance(model, str) else dict(model)
    effort = whole.get("effort") or "medium"
    return (
        {"speed": "standard"}
        | whole
        | {"effort": {"type": effort} if isinstance(effort, str) else effort}
    )


def _shown(session):
    return {
        "id": session.id,
        "type": "session",
        "agent": {**session.agent, "type": "agent"},
        "archived_at": None,
        "budget": session.budget,
        "created_at": WHEN,
        "updated_at": WHEN,
        "environment_id": session.body["environment_id"],
        "metadata": session.body.get("metadata") or {},
        "outcome_evaluations": [],
        "resources": [],
        "stats": {},
        "status": session.status,
        "title": session.body.get("title"),
        "usage": session.totals(),
        "vault_ids": [],
    }


def _thread_shown(session, thread):
    return {
        "id": thread.id,
        "type": "session_thread",
        "session_id": session.id,
        "agent": {**thread.agent, "type": "agent"},
        "archived_at": None,
        "created_at": WHEN,
        "updated_at": WHEN,
        "parent_thread_id": thread.parent,
        "status": "idle",
    }


def _page(items, query, size):
    start = int(query.get("page", ["0"])[0])
    size = int(query.get("limit", [size])[0])
    more = start + size < len(items)
    return {"data": items[start : start + size], "next_page": str(start + size) if more else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cents", type=float, default=0.1, help="what each request costs")
    parser.add_argument("--pause", type=float, default=0.0, help="seconds between two pieces")
    args = parser.parse_args()
    with HostedAPI(cents_a_request=args.cents, pause=args.pause) as api:
        print(api.url, flush=True)
        signal.sigwait({signal.SIGINT, signal.SIGTERM})


if __name__ == "__main__":
    main()
