"""A stand-in for the Claude API's Messages endpoint, served over HTTP on 127.0.0.1.

`cbc judge` run with no client builds the real anthropic.Anthropic, which reads
ANTHROPIC_BASE_URL and ANTHROPIC_API_KEY. Pointed here with a dummy key, the real SDK builds
its real requests, sends them over a real socket, retries as it would, and parses the stream
this server writes. So the code path I run for a live judging is the one tested, with no key,
no network beyond this computer, and no cost. The server keeps every request it gets (its
method, path, headers and JSON body) and answers each one by a plan.

Every shape it sends is one the Claude API reference notes give (the files of the claude-api
skill, cited here by file and line). Where they do not give a field, the field is taken from
the anthropic SDK's own types, and named so below.

- The stream is server-sent events, each "event: <type>", then "data: <JSON>", then a blank
  line, in this order: message_start, content_block_start, content_block_delta (text_delta),
  content_block_stop, message_delta (stop_reason and usage), message_stop
  (curl/examples.md lines 75-95; python/claude-api/streaming.md lines 216-225).
- message_start holds the message: its id, type, role, model, empty content and the input
  usage (curl/examples.md line 79; the usage fields input_tokens, cache_creation_input_tokens
  and cache_read_input_tokens: python/claude-api/README.md lines 243-245). Its role,
  stop_reason, stop_sequence and output_tokens, which the notes elide, follow the SDK's
  Message and Usage types.
- A thinking block may come first, opened by content_block_start with a block of type
  thinking (python/claude-api/streaming.md lines 59-61). Its text is empty: the thinking of
  Claude Opus 5.6 is omitted unless asked for (python/claude-api/README.md line 265). Its
  signature field follows the SDK's ThinkingBlock type.
- message_delta's usage holds the output count (curl/examples.md line 91;
  python/claude-api/streaming.md line 224). Its output_tokens_details, the thinking part of
  that count, follows the SDK's MessageDeltaUsage type.
- A refusal is stop_reason "refusal" with a stop_details object holding a category and an
  explanation (python/claude-api/README.md lines 432-443), and no content when declined before
  any output (shared/model-migration.md line 1408), so no output tokens either. A schema
  failure is a billed 200 with stop_reason "schema_enforcement_failed"
  (python/claude-api/README.md line 433; shared/tool-use-concepts.md line 620;
  shared/model-migration.md line 2563).
- An error is the JSON body {"type": "error", "error": {"type": ..., "message": ...},
  "request_id": ...} (shared/error-codes.md lines 39-47): sent with HTTP 529 for
  overloaded_error (shared/error-codes.md line 19), with 401 for a missing key (line 10), or
  as an "error" event in a stream that had begun, which the SDK raises as APIStatusError with
  status 200 (shared/error-codes.md lines 311-313; python/claude-api/streaming.md line 210).
- A fallback is asked for with the header anthropic-beta: server-side-fallback-2026-07-01
  and "fallbacks": "default" (shared/model-migration.md lines 1022-1027). In the reply,
  message_start names the fallback model, a content block of type fallback ({"type":
  "fallback", "from": {"model": ...}, "to": {"model": ...}}) comes first in content, and
  usage.iterations lists a "message" entry for the declined attempt and a "fallback_message"
  entry for the one that served the reply (shared/model-migration.md lines 1448-1451 and
  1480-1483). The notes do not say which event carries usage.iterations: here it is
  message_delta, the event the SDK reads it from (the message_delta branch of
  anthropic/lib/streaming/_beta_messages.py).
- A web search or a fetched page comes back inside the same reply: a server_tool_use block,
  then its web_search_tool_result or web_fetch_tool_result, whose content is the results, the
  page, or an error with an error_code in a reply that is still a 200. A page holds a document
  whose text source is what char_location citations count characters in, from 0, the end
  exclusive. usage.server_tool_use counts the searches and the pages. A long turn may stop
  with pause_turn, and is carried on by sending its content back unchanged (the web search,
  web fetch, citations and server tools pages of the API documentation, read on 2026-12-25).
- Every response carries a request-id header (python/claude-api/README.md lines 310-311).

Run as a program, it serves until stopped, for a rehearsal of the live steps by hand:
python tests/fake_api.py --plan verdict,drop --then verdict --log requests.jsonl

Rehearse only in a throwaway clone, never in a repository whose rulings/ are committed. A
ruling file made against this server is marked live and names the judge's model, so the
tally would count it as the sitting's first judging, and the real judging would be refused.
"""

import _socket
import argparse
import contextlib
import json
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from judge_standin import USAGE, consistent, pieces

DEFAULT_MODEL = "claude-opus-5-6"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# The way out to a socket that a test's fixture never replaces: the fixture patches the class
# socket.socket, and this is the method that class inherits. only_to() lets a test reach this
# server through it and nothing else.
_CONNECT = _socket.socket.connect


# --- Plans: what the server answers one request with ---------------------------------------------


def verdict(policy=consistent, *, usage=None, model=None):
    """A whole reply that ends the turn. `policy`, one of judge_standin's, makes the answer
    from the request's body."""
    return {"kind": "verdict", "policy": policy, "usage": usage, "model": model}


def refusal(category="cyber"):
    """Declined before any output: no content, stop_reason refusal, with stop_details."""
    return {"kind": "refusal", "category": category}


def schema_failure():
    """A billed reply whose output never matched the schema: some text, then the stop."""
    return {"kind": "schema_failure"}


def error_event(kind="overloaded_error", message="Overloaded"):
    """A stream that begins, then carries an error event in place of the rest."""
    return {"kind": "error_event", "error": {"type": kind, "message": message}}


def dropped():
    """A stream whose connection is closed part of the way through, with no end."""
    return {"kind": "dropped"}


def unanswered():
    """A connection closed once the request has been read, before any status line: the SDK
    sends the request again by itself."""
    return {"kind": "unanswered"}


def status(code=529, kind="overloaded_error", message="Overloaded"):
    """An HTTP error status in place of a stream."""
    return {"kind": "status", "status": code, "error": {"type": kind, "message": message}}


def fell_back(policy=consistent, *, to="claude-opus-5-5", declined_usage=None, usage=None):
    """A reply served by a fallback model after the model asked for declined it."""
    return {
        "kind": "verdict",
        "policy": policy,
        "usage": usage,
        "model": to,
        "fallback": {"to": to, "declined_usage": declined_usage},
    }


def blocks(*content, stop_reason="end_turn", usage=None, cut=False):
    """A whole reply made of the content blocks given, as the API would list them: text (with
    its citations), server_tool_use, and the result of a search or a fetched page. `cut`
    closes the connection after them, with no end. clerk_standin.py makes the blocks."""
    return {
        "kind": "blocks",
        "content": content,
        "stop_reason": stop_reason,
        "usage": usage,
        "cut": cut,
    }


PLANS = {
    "verdict": verdict,
    "refusal": refusal,
    "schema": schema_failure,
    "overloaded": error_event,
    "drop": dropped,
    "unanswered": unanswered,
    "529": status,
    "fallback": fell_back,
}


# --- What is written on the wire --------------------------------------------------------------


def sse(name, data):
    return f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode()


def _input_usage(spent):
    return {
        "input_tokens": spent["input_tokens"],
        "cache_creation_input_tokens": spent["cache_creation_input_tokens"],
        "cache_read_input_tokens": spent["cache_read_input_tokens"],
    }


def opening(model, spent, number):
    """The message_start event, and an empty thinking block."""
    return [message_start(model, spent, number), *thinking_block(0)]


def thinking_block(index):
    thinking = {"type": "thinking", "thinking": "", "signature": ""}
    return [
        sse("content_block_start", {"index": index, "content_block": thinking}),
        sse("content_block_stop", {"index": index}),
    ]


def message_start(model, spent, number):
    message = {
        "id": f"msg_fake_{number:04d}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": _input_usage(spent) | {"output_tokens": 0},
    }
    return sse("message_start", {"message": message})


def text_block(index, text):
    events = [
        sse("content_block_start", {"index": index, "content_block": {"type": "text", "text": ""}})
    ]
    for piece in pieces(text):
        delta = {"type": "text_delta", "text": piece}
        events.append(sse("content_block_delta", {"index": index, "delta": delta}))
    events.append(sse("content_block_stop", {"index": index}))
    return events


def content_block(index, block):
    """The events of one content block: text in pieces, then its citations; a tool call as
    the pieces of its JSON input; the result of a tool whole, in the event that opens it."""
    if block["type"] == "text":
        events = text_block(index, block["text"])
        cited = [
            sse(
                "content_block_delta",
                {"index": index, "delta": {"type": "citations_delta", "citation": citation}},
            )
            for citation in block.get("citations") or []
        ]
        return [*events[:-1], *cited, events[-1]]
    opened = block | {"input": {}} if block["type"] == "server_tool_use" else block
    events = [sse("content_block_start", {"index": index, "content_block": opened})]
    if block["type"] == "server_tool_use":
        # An input given as text is sent as it stands, so a test can send one that is not JSON.
        given = block["input"]
        sent = given if isinstance(given, str) else json.dumps(given)
        delta = {"type": "input_json_delta", "partial_json": sent}
        events.append(sse("content_block_delta", {"index": index, "delta": delta}))
    return [*events, sse("content_block_stop", {"index": index})]


def ending(stop_reason, spent, *, stop_details=None, iterations=None):
    """message_delta and message_stop."""
    delta = {"stop_reason": stop_reason, "stop_sequence": None}
    if stop_details is not None:
        delta["stop_details"] = stop_details
    usage = {
        "output_tokens": spent["output_tokens"],
        "output_tokens_details": {"thinking_tokens": spent["thinking_tokens"]},
    }
    if iterations is not None:
        usage["iterations"] = iterations
    if "server_tool_use" in spent:
        usage["server_tool_use"] = spent["server_tool_use"]
    return [sse("message_delta", {"delta": delta, "usage": usage}), sse("message_stop", {})]


def attempt_usage(kind, model, spent):
    """One entry of usage.iterations."""
    return {
        "type": kind,
        "model": model,
        **_input_usage(spent),
        "output_tokens": spent["output_tokens"],
    }


def events_for(plan, body, asked_for, number):
    """Every event of a streamed plan, in order; and whether the connection is to be cut
    after them, with no end."""
    spent = plan.get("usage") or USAGE
    if plan["kind"] == "blocks":
        events = opening(asked_for, spent, number)
        for index, block in enumerate(plan["content"], start=1):
            events += content_block(index, block)
        return events + ([] if plan["cut"] else ending(plan["stop_reason"], spent)), plan["cut"]
    if plan["kind"] == "refusal":
        # Declined before any output: no content, and so no output to count.
        details = {"type": "refusal", "category": plan["category"], "explanation": None}
        spent = {**spent, "output_tokens": 0, "thinking_tokens": 0}
        events = [message_start(asked_for, spent, number)]
        return events + ending("refusal", spent, stop_details=details), False
    if plan["kind"] in ("error_event", "dropped"):
        events = opening(asked_for, spent, number) + text_block(1, '{"seats": {"A": ')[:2]
        if plan["kind"] == "dropped":
            return events, True
        return events + [sse("error", {"error": plan["error"]})], False
    if plan["kind"] == "schema_failure":
        events = opening(asked_for, spent, number) + text_block(1, '{"seats": {"A": {"stance"')
        return events + ending("schema_enforcement_failed", spent), False
    # A policy from judge_standin returns its scripted reply: the text is the answer as JSON.
    answer_text = plan["policy"](body)["texts"][-1]
    model = plan.get("model") or asked_for
    iterations = None
    if not plan.get("fallback"):
        events, index = opening(model, spent, number), 1
    else:
        # Declined before any output: message_start names the fallback model, and the
        # fallback block comes first in content, before the fallback model's own blocks.
        block = {"type": "fallback", "from": {"model": asked_for}, "to": {"model": model}}
        events = [
            message_start(model, spent, number),
            sse("content_block_start", {"index": 0, "content_block": block}),
            sse("content_block_stop", {"index": 0}),
            *thinking_block(1),
        ]
        index = 2
        declined = plan["fallback"]["declined_usage"] or {**spent, "output_tokens": 0}
        iterations = [
            attempt_usage("message", asked_for, declined),
            attempt_usage("fallback_message", model, spent),
        ]
    events += text_block(index, answer_text)
    return events + ending("end_turn", spent, iterations=iterations), False


# --- The server -------------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # the test's own screen is what is checked, not this one
        pass

    def do_POST(self):
        api = self.server.api
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        number = api.keep(self.command, self.path, dict(self.headers.items()), body)
        headers = {key.lower() for key in self.headers}
        if self.path.split("?")[0] != "/v1/messages":
            return self._error(404, "not_found_error", "Not found", number)
        if not headers & {"x-api-key", "authorization"}:
            return self._error(401, "authentication_error", "invalid x-api-key", number)
        plan = api.plan_for(body)
        if plan["kind"] == "unanswered":
            self.close_connection = True
            with contextlib.suppress(OSError):
                self.connection.shutdown(socket.SHUT_RDWR)
            return None
        if plan["kind"] == "status":
            return self._error(
                plan["status"], plan["error"]["type"], plan["error"]["message"], number
            )
        asked_for = (body or {}).get("model", DEFAULT_MODEL)
        events, cut = events_for(plan, body, asked_for, number)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        self.send_header("request-id", f"req_fake_{number:04d}")
        self.end_headers()
        for event in events:
            if api.pause:
                time.sleep(api.pause)
            self.wfile.write(f"{len(event):x}\r\n".encode() + event + b"\r\n")
            self.wfile.flush()
        if cut:
            self.close_connection = True
            with contextlib.suppress(OSError):
                self.connection.shutdown(socket.SHUT_RDWR)
            return
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _error(self, code, kind, message, number):
        payload = {
            "type": "error",
            "error": {"type": kind, "message": message},
            "request_id": f"req_fake_{number:04d}",
        }
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.send_header("request-id", f"req_fake_{number:04d}")
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()


class FakeAPI:
    """The server, by its plans: each request takes the next planned answer, then `then`.

    A plan may also be a function of the request's body that returns one. Use it as a context
    manager: it serves in a thread of its own from the moment it is entered."""

    def __init__(self, *script, then=None, pause=0.0, log=None):
        self.script = list(script)
        self.then = verdict() if then is None else then
        self.pause = pause
        self.log = log
        self.requests = []
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self._server.api = self
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )

    @property
    def address(self):
        return self._server.server_address[:2]

    @property
    def url(self):
        host, port = self.address
        return f"http://{host}:{port}"

    def keep(self, method, path, headers, body):
        kept = {"method": method, "path": path, "headers": headers, "body": body}
        with self._lock:
            self.requests.append(kept)
            if self.log is not None:
                with open(self.log, "a", encoding="utf-8") as file:
                    file.write(json.dumps(kept) + "\n")
            return len(self.requests)

    def plan_for(self, body):
        with self._lock:
            plan = self.script.pop(0) if self.script else self.then
        return plan(body) if callable(plan) else plan

    def header(self, index, name):
        """A header of one request, by its name in any case, or None."""
        found = {key.lower(): value for key, value in self.requests[index]["headers"].items()}
        return found.get(name.lower())

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        return False


def only_to(address):
    """A socket.connect that reaches this server's address and nothing else."""

    def connect(sock, target):
        if tuple(target[:2]) != tuple(address):
            raise AssertionError("a test tried to reach the network")
        return _CONNECT(sock, target)

    return connect


class Hung(BaseException):
    """A test ran past its deadline: a stream that never ends fails instead of hanging.
    It is no Exception, so nothing on the way catches it as an error of the API."""


@contextlib.contextmanager
def deadline(seconds):
    """Fail the code inside after `seconds`, where the platform has an interval timer."""
    if not hasattr(signal, "setitimer"):
        yield
        return

    def expire(*args):
        raise Hung(f"no end after {seconds} seconds")

    before = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve the stand-in Messages API on 127.0.0.1.")
    parser.add_argument("--plan", default="", help=f"comma-separated, from: {', '.join(PLANS)}")
    parser.add_argument("--then", default="verdict", choices=sorted(PLANS))
    parser.add_argument("--pause", type=float, default=0.0, help="seconds before each event")
    parser.add_argument("--log", help="a file to add each request to, as one JSON line")
    args = parser.parse_args(argv)
    script = [PLANS[name]() for name in args.plan.split(",") if name]
    with FakeAPI(*script, then=PLANS[args.then](), pause=args.pause, log=args.log) as api:
        print(api.url, flush=True)
        stopped = threading.Event()
        signal.signal(signal.SIGTERM, lambda *args: stopped.set())
        with contextlib.suppress(KeyboardInterrupt):
            stopped.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
