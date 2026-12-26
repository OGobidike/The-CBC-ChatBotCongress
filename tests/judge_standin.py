"""A stand-in judge that rules in the API's streaming format, to test the blind judge.

The real Anthropic SDK talks to it through httpx2.MockTransport: no key, no network, no cost.
It keeps every request it was sent. It never reads the speeches for their merit: each ruling
it gives is made by a fixed rule, written to test the judge.

- label_biased always names Seat A the winner and scores it highest, whoever sits there. The
  seat swap must catch it: under the second key Seat A is someone else, so its winner cannot
  survive.
- consistent reads the transcript in the request and names whichever seat gave Speech 1, so
  the same speaker wins under both keys, with the same scores and stances.

A script of raw replies covers the edge cases: a given stop reason (refusal,
schema_enforcement_failed, max_tokens), text that is not JSON, JSON that breaks the form, a
reply cut off before its end, an error status, an error event once the reply has begun, a
stop by hand (Ctrl-C) while the request waits or once its reply has begun, and a server-side
fallback: a fallback block between two text blocks, as a reply that fell back mid-output
carries it, and the attempts listed apart in usage.iterations, in the shapes the SDK's beta
types give them.

tests/fake_api.py serves the same rules over a real socket, for the tests of the live path.
"""

import json
import re

import anthropic
import httpx2

from cbc.judge import LETTERS, LINES

# What every scripted reply spent unless told otherwise. On Claude Opus 5.6 ($4 in, $20 out,
# $5 a million to write the cache) one such reply costs 2,400 x 4 + 900 x 20 + 700 x 5 =
# 31,100 millionths of a dollar: $0.0311.
USAGE = {
    "input_tokens": 2_400,
    "output_tokens": 900,
    "thinking_tokens": 600,
    "cache_creation_input_tokens": 700,
    "cache_read_input_tokens": 0,
}

# A heading of the transcript, as the judge is shown it.
HEADING = re.compile(r"^Speech (\d+): the (\w+) of Seat ([A-Z])$", re.MULTILINE)


def event(name, data):
    return f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n"


def pieces(text, count=3):
    """Cut a text into a few deltas, as a stream does, wherever the cuts fall."""
    size = max(1, -(-len(text) // count))
    return [text[start : start + size] for start in range(0, len(text), size)]


def reply(
    text=None,
    stop_reason="end_turn",
    *,
    texts=None,
    model=None,
    usage=None,
    cut_off=False,
    fallback=None,
    iterations=None,
):
    """One scripted reply. `text` is its one text block (None: no text block at all), or
    `texts` gives several. `model` names another model in the reply, as a fallback does. A
    reply `cut_off` stops before the events that end a whole one. `fallback` is (index, from,
    to): a fallback block before text block `index`, from one model to the next. `iterations`
    lists the attempts apart, as usage.iterations does."""
    blocks = list(texts) if texts is not None else ([] if text is None else [text])
    return {
        "texts": blocks,
        "stop_reason": stop_reason,
        "model": model,
        "usage": USAGE if usage is None else usage,
        "cut_off": cut_off,
        "fallback": fallback,
        "iterations": iterations,
    }


def attempt(kind, model, input_tokens, output_tokens, cache_write=0, cache_read=0):
    """One entry of usage.iterations: "message" for an attempt, "fallback_message" for the
    fallback attempt that served the reply."""
    return {
        "type": kind,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": cache_write,
        "cache_read_input_tokens": cache_read,
    }


def ruled(answer, **marks):
    """A reply that carries an answer as JSON."""
    return reply(json.dumps(answer), **marks)


def failure(status, message="plain words from the stand-in"):
    """A reply that is an error status, not a stream."""
    return {"status": status, "message": message}


def error_mid_stream(kind="overloaded_error", message="Overloaded"):
    """A stream that begins (message_start, so its input was charged), then carries an
    error event in place of the rest, as the API sends one on an overload."""
    return {"error_event": {"type": kind, "message": message}}


def stopped_by_hand(streaming):
    """Ctrl-C while a request is out: before its reply has begun, or once it is streaming."""
    return {"interrupt": "streaming" if streaming else "waiting"}


def reason(letter, line, score):
    """A reason for one score. Each is different, so a test can look for every one."""
    return f"Seat {letter} earns {score} on {line} by the stand-in's rule, not by a reading."


def sheet(letter, score, stance):
    return {"stance": stance} | {
        line: {"score": score, "reason": reason(letter, line, score)} for line in LINES
    }


def answer(scores, stances, winner, margin="clear"):
    """An answer in the rubric's form: each seat with one score on every line and a stance."""
    return {
        "seats": {letter: sheet(letter, scores[letter], stances[letter]) for letter in LETTERS},
        "winner": winner,
        "margin": margin,
        "deciding_reason": f"Seat {winner} is named by the stand-in's rule. No one read it.",
    }


def a_good_answer():
    return answer({"A": 5, "B": 3, "C": 2}, {"A": "for", "B": "against", "C": "neither"}, "A")


def transcript_of(body):
    """The transcript a request carries: the text of its one user turn."""
    (message,) = body["messages"]
    assert message["role"] == "user" and isinstance(message["content"], str)
    return message["content"]


def speaking_order(body):
    """The seats in the order they first spoke, read from the transcript's headings."""
    order = []
    for _, _, letter in HEADING.findall(transcript_of(body)):
        if letter not in order:
            order.append(letter)
    return order


def label_biased(body):
    """Seat A wins and scores highest, whoever sits there."""
    stances = {"A": "for", "B": "against", "C": "neither"}
    return ruled(answer({"A": 5, "B": 3, "C": 2}, stances, "A", "decisive"))


def consistent(body):
    """The seat that gave Speech 1 wins. Every speaker gets the same sheet under any key."""
    first, second, third = speaking_order(body)
    scores = {first: 5, second: 3, third: 2}
    stances = {first: "for", second: "against", third: "neither"}
    return ruled(answer(scores, stances, first))


def streamed(planned, model):
    """One scripted reply as server-sent events: an empty thinking block with a signature,
    then each text block in a few deltas, then the stop reason and the usage."""
    spent = planned["usage"]
    opening = {
        "id": "msg_standin_judge",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {
            "input_tokens": spent["input_tokens"],
            "output_tokens": 0,
            "cache_creation_input_tokens": spent["cache_creation_input_tokens"],
            "cache_read_input_tokens": spent["cache_read_input_tokens"],
        },
    }
    thinking = {"type": "thinking", "thinking": "", "signature": ""}
    signed = {"type": "signature_delta", "signature": "signed-by-the-stand-in-judge"}
    events = [
        event("message_start", {"message": opening}),
        event("content_block_start", {"index": 0, "content_block": thinking}),
        event("content_block_delta", {"index": 0, "delta": signed}),
        event("content_block_stop", {"index": 0}),
    ]
    index = 0
    for number, text in enumerate(planned["texts"]):
        if planned["fallback"] and planned["fallback"][0] == number:
            _, before, after = planned["fallback"]
            index += 1
            block = {
                "type": "fallback",
                "from": {"model": before},
                "to": {"model": after},
                "trigger": {"type": "refusal", "category": None},
            }
            events.append(event("content_block_start", {"index": index, "content_block": block}))
            events.append(event("content_block_stop", {"index": index}))
        index += 1
        start = {"type": "text", "text": ""}
        events.append(event("content_block_start", {"index": index, "content_block": start}))
        for piece in pieces(text):
            delta = {"type": "text_delta", "text": piece}
            events.append(event("content_block_delta", {"index": index, "delta": delta}))
        events.append(event("content_block_stop", {"index": index}))
    if planned["cut_off"]:
        return "".join(events)
    ending = {"stop_reason": planned["stop_reason"], "stop_sequence": None}
    counted = {
        "output_tokens": spent["output_tokens"],
        "output_tokens_details": {"thinking_tokens": spent["thinking_tokens"]},
    }
    if planned["iterations"] is not None:
        counted["iterations"] = planned["iterations"]
    events += [
        event("message_delta", {"delta": ending, "usage": counted}),
        event("message_stop", {}),
    ]
    return "".join(events)


def _begun_then(planned, model):
    """The opening of a stream, then a stop by hand or an error event in place of the rest."""
    began = streamed(reply("{", cut_off=True), model)
    yield began.split("\n\n", 1)[0].encode("utf-8") + b"\n\n"  # message_start alone
    if "interrupt" in planned:
        raise KeyboardInterrupt
    yield event("error", {"error": planned["error_event"]}).encode("utf-8")


class JudgeServer:
    """Answers each request with the next scripted reply, then by the `then` policy.

    A scripted entry is a reply, or a policy: a function of the request's body that returns
    one. The server names itself as the model of every reply unless told otherwise, so a
    ruling made from it cannot be read as the work of a Claude model.
    """

    def __init__(self, *script, then=None, model="stand-in-judge"):
        self.script = list(script)
        self.then = then
        self.model = model
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        body = json.loads(request.content)
        if self.script:
            planned = self.script.pop(0)
        elif self.then is not None:
            planned = self.then
        else:
            raise AssertionError("the stand-in judge was asked more often than it was scripted")
        if callable(planned):
            planned = planned(body)
        if "status" in planned:
            error = {"type": "error", "error": {"type": "api_error", "message": planned["message"]}}
            return httpx2.Response(planned["status"], json=error)
        if planned.get("interrupt") == "waiting":
            raise KeyboardInterrupt
        if "interrupt" in planned or "error_event" in planned:
            return httpx2.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_begun_then(planned, self.model),
            )
        reply_text = streamed(planned, planned["model"] or self.model)
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=reply_text)

    def body(self, index):
        return json.loads(self.requests[index].content)

    def bodies(self):
        return [self.body(index) for index in range(len(self.requests))]

    def client(self):
        return anthropic.Anthropic(
            api_key="not-a-real-key",
            base_url="https://stand-in.invalid",
            http_client=httpx2.Client(transport=httpx2.MockTransport(self)),
            max_retries=0,
        )
