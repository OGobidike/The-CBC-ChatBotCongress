"""The live path, end to end: `cbc judge` with no client handed in, so it builds the real
anthropic.Anthropic itself, as it does for me, and that client talks over a real socket to a
stand-in of the Messages API on 127.0.0.1 (tests/fake_api.py), with a dummy key.

The records judged are stand-in sittings marked as live, made in each test's own folder. No
test here reaches beyond this computer, and none judges a record in sittings/.
"""

import io
import json
import os
import shlex
import signal
import socket
import threading
import time
from datetime import UTC, datetime

import pytest
from fake_api import (
    FALLBACK_BETA,
    FakeAPI,
    deadline,
    dropped,
    error_event,
    events_for,
    fell_back,
    only_to,
    refusal,
    schema_failure,
    status,
    unanswered,
    verdict,
)
from judge_standin import USAGE
from test_judge import saves_that_fail
from test_rulings_folder import ROOT, a_live_record

from cbc import judge, ruling
from cbc.cli import CUT_OFF, main
from cbc.pricing import PRICES, dollars
from cbc.printer import WIDTH

NOW = datetime(2026, 12, 23, 9, 0, 0, tzinfo=UTC)
RULING = "rulings/s.claude-opus-5-6.json"
DUMMY_KEY = "sk-ant-dummy"
PROXIES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
# Long enough for the SDK's own waits between its retries of a 529, short enough that a
# stream that never ends fails the test.
SECONDS = 30


@pytest.fixture
def live(tmp_path, monkeypatch):
    """A live-marked stand-in record in sittings/s.json, and a function that starts the
    stand-in API with the plans given and points the real SDK at it, by the same variables
    a user sets, with a dummy key."""
    a_live_record(tmp_path, monkeypatch)
    started = []

    def serve(*script, then=None):
        api = FakeAPI(*script, then=then).__enter__()
        started.append(api)
        monkeypatch.setattr(socket.socket, "connect", only_to(api.address))
        for name in (*PROXIES, "ANTHROPIC_AUTH_TOKEN"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", DUMMY_KEY)
        monkeypatch.setenv("ANTHROPIC_BASE_URL", api.url)
        return api

    with deadline(SECONDS):
        yield serve
    for api in started:
        api.__exit__(None, None, None)


def judge_live(*args):
    """Run cbc judge as I run it: no client handed in. Returns the exit code and the screen."""
    out = io.StringIO()
    code = main(["judge", *args], out=out, now=NOW)
    return code, out.getvalue()


def flat(text):
    return " ".join(text.split())


def wide(printed):
    """Lines wider than the terminal that are not a lone command to copy."""
    return [
        line
        for line in printed.splitlines()
        if len(line) > WIDTH and not line.startswith(("Carry on with", "Print it", "Move it"))
    ]


def expected_body(sheet_file, number, record, room=None):
    """The body the SDK should send for one ruling: judge.build_request's, with the beta list
    sent as a header instead, and the stream asked for."""
    keys = judge.keys(sheet_file["seed"], judge.seat_names(record))
    request = judge.build_request(
        record, keys[number], sheet_file["judge"], judge.rubric_text(), room
    )
    request.pop("betas", None)
    return request | {"stream": True}


@pytest.mark.parametrize("fallbacks", [False, True], ids=["fallbacks off", "fallbacks on"])
def test_a_whole_live_judging_goes_through_the_real_sdk(live, fallbacks):
    api = live()
    code, printed = judge_live("sittings/s.json", *(["--fallbacks"] if fallbacks else []))
    assert code == 0, printed
    kept = ruling.load(RULING)
    record = json.loads(open("sittings/s.json", "rb").read())
    assert kept["provenance"] == "live"
    assert [made["state"] for made in kept["rulings"]] == ["ruled", "ruled", "ruled"]
    assert ruling.faults(kept, open("sittings/s.json", "rb").read()) == []
    assert len(api.requests) == 3
    for number, sent in enumerate(api.requests):
        assert sent["method"] == "POST"
        assert sent["path"].split("?")[0] == "/v1/messages"
        assert sent["body"] == expected_body(kept, number, record)
        # This SDK sends the key as a bearer token, under the API version it is built for.
        assert api.header(number, "authorization") == f"Bearer {DUMMY_KEY}"
        assert api.header(number, "anthropic-version")
        assert api.header(number, "anthropic-beta") == (FALLBACK_BETA if fallbacks else None)
    assert wide(printed) == []


def test_the_cost_on_screen_is_the_usage_the_server_sent_at_the_listed_prices(live):
    sent = [
        {**USAGE, "input_tokens": 3_100, "output_tokens": 1_250, "cache_creation_input_tokens": 0},
        {**USAGE, "input_tokens": 2_950, "output_tokens": 870, "cache_read_input_tokens": 4_000},
        {**USAGE, "input_tokens": 1_000, "output_tokens": 2_222, "cache_creation_input_tokens": 9},
    ]
    live(*(verdict(usage=usage) for usage in sent))
    code, printed = judge_live("sittings/s.json")
    assert code == 0
    price = PRICES["claude-opus-5-6"]
    expected = (
        sum(
            usage["input_tokens"] * price.input
            + usage["output_tokens"] * price.output
            + usage["cache_creation_input_tokens"] * price.cache_write
            + usage["cache_read_input_tokens"] * price.cache_read
            for usage in sent
        )
        / 1_000_000
    )
    assert f"Cost: about {dollars(expected)} for 3 requests." in flat(printed)
    kept = ruling.load(RULING)
    assert [made["asked"][0]["usage"] for made in kept["rulings"]] == sent
    assert ruling.cost(kept) == (pytest.approx(expected), 0)


def test_a_refusal_is_kept_as_a_declined_ruling_and_the_judging_goes_on(live):
    api = live(verdict(), refusal())
    code, printed = judge_live("sittings/s.json")
    assert code == 0
    kept = ruling.load(RULING)
    assert [made["state"] for made in kept["rulings"]] == ["ruled", "declined", "ruled"]
    assert [entry["stop_reason"] for entry in kept["rulings"][1]["asked"]] == ["refusal"]
    assert len(api.requests) == 3  # a refusal is not asked again
    assert "The swap (first key against second): no verdict, because" in flat(printed)
    assert wide(printed) == []


def test_a_schema_failure_is_asked_again_and_both_requests_are_kept(live):
    api = live(verdict(), schema_failure())
    code, printed = judge_live("sittings/s.json")
    assert code == 0
    kept = ruling.load(RULING)
    assert [made["state"] for made in kept["rulings"]] == ["ruled", "ruled", "ruled"]
    asked = kept["rulings"][1]["asked"]
    assert [entry["stop_reason"] for entry in asked] == ["schema_enforcement_failed", "end_turn"]
    assert asked[0]["faults"] == ["the reply stopped with schema_enforcement_failed"]
    assert len(api.requests) == 4
    assert api.requests[2]["body"] == api.requests[1]["body"]  # asked again as it was
    # The screen lists both tries of the ruling asked again, and says nothing was cut off.
    lines = [line.strip() for line in printed.splitlines()]
    assert "try 1: the reply stopped with schema_enforcement_failed" in lines
    assert "try 2: ruled" in lines
    assert CUT_OFF not in flat(printed)
    assert wide(printed) == []


@pytest.mark.parametrize(
    "plan, said",
    [
        (error_event, "Claude replied with an error: Overloaded"),
        (dropped, "The connection to Claude was lost before the ruling was whole."),
    ],
    ids=["an error event mid-stream", "a dropped connection"],
)
def test_a_reply_cut_off_part_way_is_said_to_be_in_no_file_and_carried_on(live, plan, said):
    api = live(verdict(), plan())
    code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert said in shown
    assert CUT_OFF in shown
    assert f"The rulings saved so far (1 of 3) are kept in {RULING}." in shown
    assert len(ruling.load(RULING)["rulings"]) == 1
    assert len(api.requests) == 2  # a stream that began is never sent again by the SDK
    assert wide(printed) == []
    # The command the screen gives carries it on, through the real SDK again.
    (command,) = [line for line in printed.splitlines() if line.startswith("Carry on with:")]
    words = shlex.split(command.removeprefix("Carry on with: "))
    assert words[:3] == ["cbc", "judge", "--resume"]
    code, printed = judge_live(*words[2:])
    assert code == 0
    assert len(ruling.load(RULING)["rulings"]) == 3
    assert len(api.requests) == 4


def test_an_overloaded_api_is_retried_by_the_sdk_then_said_plainly(live):
    # The SDK tries a 529 again twice by itself. All three fail here, so the judging stops,
    # with no reply begun and so none cut off.
    api = live(verdict(), status(529), status(529), status(529))
    code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert "Claude replied with an error: Overloaded" in shown
    assert CUT_OFF not in shown
    assert f"The rulings saved so far (1 of 3) are kept in {RULING}." in shown
    assert len(api.requests) == 4
    assert len(ruling.load(RULING)["rulings"]) == 1


def test_a_stop_by_hand_while_the_sdk_waits_to_retry_a_529_cuts_off_no_request(live):
    # Ruling 2's only request got a 529, which begins no reply and is not charged. Ctrl-C
    # comes while the SDK waits to send it again (its first wait is at least 0.375 seconds),
    # so no request is out, and the screen does not say one was cut off.
    api = live(verdict(), status(529))

    def press_ctrl_c():
        while len(api.requests) < 2:
            time.sleep(0.01)
        time.sleep(0.15)
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=press_ctrl_c, daemon=True).start()
    code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert "Stopped." in shown
    assert CUT_OFF not in shown
    assert f"The rulings saved so far (1 of 3) are kept in {RULING}." in shown
    assert len(api.requests) == 2
    assert wide(printed) == []


def test_a_request_lost_before_its_reply_began_and_sent_again_is_said_to_be_in_no_file(live):
    # The connection of ruling 2's first request is closed once the server has read it,
    # before any reply. The SDK sends it again by itself, and the resend is kept, so the file
    # lists 3 requests of the 4 sent. The first may have been charged, and the screen says so.
    api = live(verdict(), unanswered())
    code, printed = judge_live("sittings/s.json")
    assert code == 0, printed
    kept = ruling.load(RULING)
    assert [made["state"] for made in kept["rulings"]] == ["ruled", "ruled", "ruled"]
    assert len(api.requests) == 4
    assert ruling.requests_sent(kept) == 3
    assert api.requests[2]["body"] == api.requests[1]["body"]
    assert CUT_OFF in flat(printed)
    assert wide(printed) == []


# A request whose connection was lost after the server read it may have been charged, even
# when the SDK sends it again. Every screen a judging can stop on says so, and only then.


def test_a_lost_request_then_a_connection_never_restored_is_said_to_be_in_no_file(live):
    # Ruling 2's request and both of the SDK's resends are each lost once read: three
    # requests that may have been charged, none kept.
    api = live(verdict(), unanswered(), unanswered(), unanswered())
    code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert "The connection to Claude was lost before the ruling was whole." in shown
    assert CUT_OFF in shown
    assert f"The rulings saved so far (1 of 3) are kept in {RULING}." in shown
    assert len(api.requests) == 4
    assert wide(printed) == []


def test_a_lost_request_then_an_error_status_is_said_to_be_in_no_file(live):
    # The resends of ruling 2's lost request get 529s, which begin no reply: the lost first
    # attempt alone is what the screen owns.
    api = live(verdict(), unanswered(), status(529), status(529))
    code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert "Claude replied with an error: Overloaded" in shown
    assert CUT_OFF in shown
    assert len(api.requests) == 4


def test_a_stop_at_the_cost_limit_after_a_lost_request_says_it_is_in_no_file(live):
    # Ruling 1's first request is lost once read and sent again by the SDK; the resend is
    # kept. The limit then stops the judging before ruling 2.
    api = live(unanswered(), verdict())
    code, printed = judge_live("sittings/s.json", "--max-cost", "0.03")
    assert code == 0
    shown = flat(printed)
    assert "Stopped before the second ruling" in shown
    assert CUT_OFF in shown
    assert len(api.requests) == 2
    assert ruling.requests_sent(ruling.load(RULING)) == 1


def test_a_failed_save_after_a_lost_request_says_it_is_in_no_file(live, monkeypatch):
    api = live(verdict(), unanswered())
    saves_that_fail(monkeypatch, 2, PermissionError(13, "Permission denied"))
    code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert "is kept in s.claude-opus-5-6.rescued.json instead" in shown
    assert CUT_OFF in shown
    assert len(api.requests) == 3


def test_a_stop_by_hand_while_the_sdk_waits_to_resend_a_lost_request_says_so(live):
    # Ctrl-C comes after ruling 2's request was lost once read, while the SDK waits to send
    # it again (its first wait is at least 0.375 seconds).
    api = live(verdict(), unanswered())

    def press_ctrl_c():
        while len(api.requests) < 2:
            time.sleep(0.01)
        time.sleep(0.15)
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=press_ctrl_c, daemon=True).start()
    code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert "Stopped." in shown
    assert CUT_OFF in shown
    assert len(api.requests) == 2


def test_a_connection_never_made_cuts_off_no_request(tmp_path, monkeypatch):
    # Nothing listens on the port, so no request is ever sent, and none is said to be cut off.
    a_live_record(tmp_path, monkeypatch)
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    # The suite's guard refuses every connection with its own error: this one may reach the
    # closed port alone, so the refusal is the system's, as on a real machine.
    monkeypatch.setattr(socket.socket, "connect", only_to(("127.0.0.1", port)))
    for name in (*PROXIES, "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", DUMMY_KEY)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{port}")
    with deadline(SECONDS):
        code, printed = judge_live("sittings/s.json")
    assert code == 1
    shown = flat(printed)
    assert "The connection to Claude was lost before the ruling was whole." in shown
    assert CUT_OFF not in shown


def test_a_fallback_reply_is_spotted_and_listed_apart_by_the_tally(live):
    # Fallbacks on: ruling 2 is declined by the judge and served by Claude Opus 5.5.
    declined = {**USAGE, "output_tokens": 0}
    api = live(verdict(), fell_back(declined_usage=declined))
    code, printed = judge_live("sittings/s.json", "--fallbacks")
    assert code == 0
    assert api.header(1, "anthropic-beta") == FALLBACK_BETA
    kept = ruling.load(RULING)
    second = kept["rulings"][1]["asked"][0]
    assert second["model"] == "claude-opus-5-5"
    assert [(attempt["type"], attempt["model"]) for attempt in second["iterations"]] == [
        ("message", "claude-opus-5-6"),
        ("fallback_message", "claude-opus-5-5"),
    ]
    assert ruling.fallback_model(kept, kept["rulings"][1]) == "claude-opus-5-5"
    # Each attempt is priced at the model that ran it.
    opus_56, opus_55 = PRICES["claude-opus-5-6"], PRICES["claude-opus-5-5"]
    by_attempt = (
        declined["input_tokens"] * opus_56.input
        + declined["cache_creation_input_tokens"] * opus_56.cache_write
        + USAGE["input_tokens"] * opus_55.input
        + USAGE["output_tokens"] * opus_55.output
        + USAGE["cache_creation_input_tokens"] * opus_55.cache_write
    ) / 1_000_000
    assert ruling.cost({"judge": kept["judge"], "rulings": [kept["rulings"][1]]}) == (
        pytest.approx(by_attempt),
        0,
    )
    docket = str(ROOT / "docket" / "motions.md")
    out = io.StringIO()
    assert main(["tally", RULING, "--docket", docket], out=out) == 0
    shown = flat(out.getvalue())
    assert "replied: claude-opus-5-5; ruled" in flat(printed)
    assert "No sitting has a verdict." in shown
    assert (
        f"No verdict in 1 sitting: {RULING}: ruling 2 was made by claude-opus-5-5, a fallback"
        in shown
    )


def stream_of(plan):
    """The events the stand-in API writes for a plan, each as its type and data."""
    events, _ = events_for(plan, {"model": "claude-opus-5-6"}, "claude-opus-5-6", 1)
    parsed = []
    for event in events:
        name, data = event.decode().strip().split("\n")
        parsed.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return parsed


def test_the_stand_in_sends_a_fallback_block_first_in_content():
    # A fallback before any output: message_start names the fallback model, and the fallback
    # block comes first in content, as the API reference describes.
    events = stream_of(fell_back(lambda body: {"texts": ['{"winner": "A"}']}))
    assert events[0][1]["message"]["model"] == "claude-opus-5-5"
    opened = [
        (data["index"], data["content_block"]["type"])
        for name, data in events
        if name == "content_block_start"
    ]
    assert opened == [(0, "fallback"), (1, "thinking"), (2, "text")]


def test_the_stand_in_counts_no_output_for_a_refusal_before_any_output():
    events = stream_of(refusal())
    assert [name for name, _ in events] == ["message_start", "message_delta", "message_stop"]
    (usage,) = [data["usage"] for name, data in events if name == "message_delta"]
    assert usage["output_tokens"] == 0
    assert usage["output_tokens_details"] == {"thinking_tokens": 0}


def test_the_stand_in_server_says_to_rehearse_only_in_a_throwaway_clone():
    # Ruling files made against it are marked live, so they must never be committed.
    import fake_api

    said = flat(fake_api.__doc__)
    assert "Rehearse only in a throwaway clone, never in a repository whose rulings/ are" in said
