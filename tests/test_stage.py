"""The commands of the hosted chamber, run whole against a stand-in of the hosted service."""

import io
import json
import re
import shlex
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import FakeClient, hosted_client_for, reply
from fake_api import deadline
from hosted_standin import HostedAPI, as_told, call
from judge_standin import JudgeServer, consistent

from cbc import agents, hosted, printer
from cbc.cli import main
from cbc.record import load, save, verify

MOTION = "This house would rather be right than kind."
ON_THE_DOCKET = "This house would rather have a map than a guide."
WHEN = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
HAIKU = "claude-haiku-5-5"


@pytest.fixture(autouse=True)
def ends_in_time():
    with deadline(25):
        yield


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(hosted, "sleep", lambda seconds: None)


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


class Desk:
    """A terminal with one stand-in service behind it."""

    def __init__(self, api, monkeypatch):
        self.api, self.client = api, hosted_client_for(api, monkeypatch)

    def run(self, *argv, client=None, now=WHEN):
        out = io.StringIO()
        code = main([str(one) for one in argv], client=client or self.client, out=out, now=now)
        wide = [line for line in out.getvalue().splitlines() if len(line) > printer.WIDTH]
        assert all(re.match(r"\S.* with.*: cbc |^\s*\S+$", line) for line in wide), wide
        return code, out.getvalue()


@pytest.fixture
def desk(monkeypatch):
    started = []

    def start(*usher, ready=True, **switches):
        api = HostedAPI(*usher, **switches).__enter__()
        started.append(api)
        one = Desk(api, monkeypatch)
        if ready:
            assert one.run("hosted", "setup")[0] == 0
        return one

    yield start
    for api in started:
        api.__exit__(None, None, None)


def flat(text):
    return " ".join(text.split())


def the_command(printed, label):
    """The arguments of the one command printed after this label."""
    [line] = [line for line in printed.splitlines() if line.startswith(label)]
    program, *argv = shlex.split(line.removeprefix(label))
    assert program == "cbc"
    return argv


# --- Setting it up ------------------------------------------------------------------------------


def test_setup_makes_what_is_missing_and_says_what_it_made(desk):
    one = desk(ready=False)
    code, printed = one.run("hosted", "setup")
    assert code == 0
    assert "Made: the environment, Broad, Cicero, Omnibus, Usher." in flat(printed)
    assert f"ready for speakers on {HAIKU} at medium effort" in flat(printed)
    assert "nothing was spent" in flat(printed)
    assert "in place already" not in printed
    assert len(one.api.agents) == 4
    assert one.api.sessions == {}


@pytest.mark.parametrize("lost", range(1, 6))
def test_a_reply_lost_while_setting_up_never_leaves_a_twin(desk, lost):
    # An agent can't be deleted, so a request that may have arrived is not sent again blindly.
    one = desk(ready=False)
    made, posts = one.api.route, []

    def route(method, parts, query, body):
        reply = made(method, parts, query, body)
        if method == "POST":
            posts.append(parts)
            if len(posts) == lost:
                raise ConnectionError
        return reply

    one.api.route = route
    code, printed = one.run("hosted", "setup")
    assert code == 1
    assert "The connection to Claude was lost." in printed
    assert "Run it again: it makes only what is missing." in flat(printed)
    assert one.run("hosted", "setup")[0] == 0
    assert len(one.api.agents) == 4
    assert len(one.api.environments) == 1


def test_setup_run_again_makes_nothing(desk):
    one = desk()
    code, printed = one.run("hosted", "setup")
    assert code == 0
    assert "Everything was in place already" in flat(printed)
    assert len(one.api.agents) == 4
    assert {agent["version"] for agent in one.api.agents.values()} == {1}


def test_setup_says_what_it_brought_up_to_date(desk, monkeypatch):
    one = desk()
    monkeypatch.setitem(agents.FIXED, "usher", "Pass the word on, briefly.")
    _, printed = one.run("hosted", "setup")
    assert "Brought up to date: Usher." in flat(printed)
    assert "Made:" not in printed


def test_each_model_and_effort_has_speakers_of_its_own(desk):
    one = desk()
    _, printed = one.run("hosted", "setup", "--model", "claude-fable-5-2", "--effort", "high")
    assert "ready for speakers on claude-fable-5-2 at high effort" in flat(printed)
    assert len(one.api.agents) == 8


def test_setup_says_when_the_beta_is_closed_to_the_account(desk):
    one = desk(ready=False)
    one.api.refuse["GET"] = (403, "permission_error", "Managed Agents is not on")
    code, printed = one.run("hosted", "setup")
    assert code == 1
    assert "Claude replied with an error: Managed Agents is not on" in flat(printed)


# --- Holding one --------------------------------------------------------------------------------


def test_a_hosted_sitting_is_held_and_recorded(desk):
    one = desk()
    code, printed = one.run("debate", "--hosted", MOTION)
    path = Path("sittings/2027-01-02-this-house-would-rather-be-right-than-kind-hosted.json")
    assert code == 0
    record = load(path)
    assert verify(record) == []
    assert len(record["speeches"]) == 9
    assert record["settings"] == {
        "model": HAIKU,
        "effort": "medium",
        "max_tokens": None,
        "words": {"opening": 220, "rebuttal": 180, "closing": 120},
        "chair": "tool",
        "fallbacks": False,
    }
    assert record["hosted"]["cap_cents"] == 15
    assert the_command(printed, "Replay it with:") == ["replay", str(path)]


def test_before_it_spends_it_says_who_holds_the_cap(desk):
    _, printed = desk().run("debate", "--hosted", MOTION)
    before = flat(printed.split("BROAD  opening")[0])
    assert f"9 speeches to come, on {HAIKU}, held on Claude Managed Agents." in before
    assert "Anthropic holds the cap: 15 cents for the whole sitting (--max-cost)." in before
    assert "can pass it by the requests already running" in before


def test_the_cap_is_what_max_cost_says(desk):
    one = desk()
    one.run("debate", "--hosted", MOTION, "--max-cost", "0.29", "--out", "a.json")
    assert load("a.json")["hosted"]["cap_cents"] == 29
    [session] = one.api.sessions.values()
    assert session.budget["max_list_cost"]["amount"] == "29"


@pytest.mark.parametrize("cap", ["0", "0.005", "0.155", "-1", "nan"])
def test_a_cap_that_is_no_whole_number_of_cents_is_refused(desk, cap):
    one = desk()
    code, printed = one.run("debate", "--hosted", MOTION, "--max-cost", cap, "--out", "a.json")
    assert code == 2
    assert "--max-cost" in printed
    assert not Path("a.json").exists()
    assert one.api.sessions == {}


@pytest.mark.parametrize("flags", [["--chair", "user"], ["--no-fallbacks"]])
def test_flags_of_the_local_road_are_refused(desk, flags):
    code, printed = desk().run("debate", "--hosted", MOTION, *flags)
    assert code == 2
    assert "Leave out --chair and --no-fallbacks" in flat(printed)


def test_without_its_agents_no_sitting_begins(desk):
    one = desk(ready=False)
    code, printed = one.run("debate", "--hosted", MOTION, "--effort", "low", "--out", "a.json")
    assert code == 2
    assert "not set up for speakers on claude-haiku-5-5 at low effort" in flat(printed)
    assert the_command(printed, "Set it up with:") == [
        "hosted",
        "setup",
        "--model",
        HAIKU,
        "--effort",
        "low",
    ]
    assert not Path("a.json").exists()
    assert one.run(*the_command(printed, "Set it up with:"))[0] == 0
    assert one.run("debate", "--hosted", MOTION, "--effort", "low", "--out", "a.json")[0] == 0


def rule_on(one, name, *flags):
    """Hold a local sitting on the motion, have it judged, and enter its ruling in the Book."""
    kept = f"sittings/{name}.json"
    client = FakeClient(*[reply(f"Speech {n}.") for n in range(1, 10)])
    assert one.run("debate", MOTION, *flags, "--out", kept, client=client)[0] == 0
    judging = JudgeServer(then=consistent).client()
    assert one.run("judge", kept, client=judging)[0] == 0
    assert one.run("book", "enter")[0] == 0


def test_a_past_ruling_is_never_handed_to_hosted_speakers(desk):
    one = desk()
    rule_on(one, "local")
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 2
    assert "add --unseen" in flat(printed)
    assert one.api.sessions == {}
    code, printed = one.run("debate", "--hosted", MOTION, "--unseen", "--out", "a.json")
    assert code == 0
    assert load("a.json")["book"]["handed"] is False


def test_what_sets_a_hosted_sitting_apart_from_the_one_ruled_on_is_said_in_plain_words(desk):
    one = desk()
    rule_on(one, "local", "--model", HAIKU)
    _, printed = one.run("debate", "--hosted", MOTION, "--unseen", "--out", "a.json")
    assert (
        "This sitting is not held as case-001 was: it is held on Claude Managed Agents, and that "
        "one was not. So a difference"
    ) in flat(printed)


def test_every_other_difference_is_named_beside_it(desk):
    one = desk()
    rule_on(one, "local", "--model", HAIKU, "--effort", "low")
    _, printed = one.run("debate", "--hosted", MOTION, "--unseen", "--out", "a.json")
    assert (
        "case-001 was: effort is medium here and was low there; it is held on Claude Managed "
        "Agents, and that one was not. So"
    ) in flat(printed)


def test_a_local_sitting_that_meets_the_ruling_on_a_hosted_one_is_told_the_same(desk):
    one = desk()
    one.run("debate", "--hosted", MOTION, "--out", "sittings/a.json")
    one.run("judge", "sittings/a.json", client=JudgeServer(then=consistent).client())
    assert one.run("book", "enter")[0] == 0
    client = FakeClient(*[reply(f"Speech {n}.") for n in range(1, 10)])
    _, printed = one.run("debate", MOTION, "--model", HAIKU, "--out", "b.json", client=client)
    assert (
        "This sitting is not held as case-001 was: that one was held on Claude Managed Agents, "
        "and this one is not. So a difference"
    ) in flat(printed)


def test_an_unusable_key_is_said_plainly(desk):
    one = desk()
    one.api.refuse["GET"] = (401, "authentication_error", "invalid x-api-key")
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 2
    assert "Claude did not accept the API key." in printed
    assert not Path("a.json").exists()


# --- Stopping and carrying on --------------------------------------------------------------------


def test_at_the_cap_the_command_offered_carries_it_to_the_end(desk):
    one = desk(cents_a_request=0.13)
    code, printed = one.run("debate", "--hosted", MOTION, "--max-cost", "0.02", "--out", "a.json")
    assert code == 0
    assert "has reached its cap of 2 cents" in flat(printed)
    for _ in range(4):
        argv = the_command(printed, "Carry on with a higher limit:")
        assert argv[:3] == ["debate", "--resume", "a.json"]
        code, printed = one.run(*argv)
        assert code == 0
        assert f"holds the cap: {round(float(argv[-1]) * 100)} cents" in flat(printed)
        if "THE FLOW" in printed:
            break
    assert len(load("a.json")["speeches"]) == 9
    assert len(one.api.sent("POST", "/v1/sessions")) == 1


def test_at_the_cap_before_the_first_speech_the_offer_is_a_whole_cap_more(desk):
    one = desk(cents_a_request=1)
    _, printed = one.run("debate", "--hosted", MOTION, "--max-cost", "0.01", "--out", "a.json")
    assert load("a.json")["speeches"] == []
    assert the_command(printed, "Carry on with a higher limit:")[-1] == "0.16"


def test_when_no_session_is_opened_no_file_is_left(desk):
    one = desk()
    one.api.refuse[("POST", "/v1/sessions")] = (400, "invalid_request_error", "not today")
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 1
    assert "Claude replied with an error: not today" in flat(printed)
    assert "No session was opened, so no file was written." in flat(printed)
    assert not Path("a.json").exists()


def test_carried_on_without_a_higher_cap_it_says_so_again(desk):
    one = desk()
    one.run("debate", "--hosted", MOTION, "--max-cost", "0.02", "--out", "a.json")
    code, printed = one.run("debate", "--resume", "a.json")
    assert code == 0
    assert "has reached its cap of 2 cents" in flat(printed)
    assert the_command(printed, "Carry on with a higher limit:")


def test_carried_on_it_shows_the_cap_the_service_holds(desk):
    # Raised by a request whose reply was lost, so the record still says 2 cents.
    one = desk(cents_a_request=0.3)
    one.run("debate", "--hosted", MOTION, "--max-cost", "0.02", "--out", "1.json")
    [session] = one.api.sessions.values()
    with session.changed:
        session.budget = {"type": "limit", "max_list_cost": {"amount": "200", "currency": "USD"}}
        session.changed.notify_all()
    code, printed = one.run("debate", "--resume", "1.json")
    assert code == 0
    assert "Anthropic holds the cap: 200 cents" in flat(printed)
    assert "2 cents for" not in flat(printed).replace("200 cents", "")


def test_a_sitting_whose_cap_was_taken_away_is_not_carried_on(desk):
    one = desk(cents_a_request=0.3)
    one.run("debate", "--hosted", MOTION, "--max-cost", "0.02", "--out", "1.json")
    [session] = one.api.sessions.values()
    session.budget = None
    asked = len(one.api.sent("POST", "/events"))
    code, printed = one.run("debate", "--resume", "1.json")
    assert code == 2
    assert "its cap was taken away" in flat(printed)
    assert len(one.api.sent("POST", "/events")) == asked


def test_a_speaker_the_service_has_ended_is_named(desk):
    one = desk(*[as_told] * 5, [call("Broad", dies=True)])
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "1.json")
    assert code == 1
    said = flat(printed)
    assert "Anthropic's side has ended the thread of Broad, so this sitting cannot be" in said
    assert "--resume" not in said


def test_a_lower_cap_is_refused(desk):
    one = desk()
    one.run("debate", "--hosted", MOTION, "--max-cost", "0.02", "--out", "a.json")
    code, printed = one.run("debate", "--resume", "a.json", "--max-cost", "0.01")
    assert code == 2
    assert "a cap can only be raised, and this one is 2 cents" in flat(printed)


def test_a_sitting_stopped_before_its_first_speech_keeps_its_record(desk):
    one = desk([], [], [])
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 1
    assert "speech 1 was asked for 3 times, and at the last Broad was not called" in flat(printed)
    assert "(0 of 9 speeches)" in flat(printed)
    argv = the_command(printed, "Carry on with:")
    assert one.run(*argv)[0] == 0
    assert len(load("a.json")["speeches"]) == 9


def test_when_the_service_gives_up_its_own_words_are_shown(desk):
    one = desk("gives up", "gives up", "gives up")
    one.api.error["message"] = "You have reached your specified API usage limits."
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 1
    assert "You have reached your specified API usage limits." in flat(printed)


def test_a_lost_connection_says_how_to_carry_on(desk):
    one = desk(as_told, "hangs", cuts={"session": [None, *[0] * 50]})
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 1
    assert "The connection to Claude was lost" in printed
    assert "(1 of 9 speeches)" in flat(printed)
    assert the_command(printed, "Carry on with:") == ["debate", "--resume", "a.json"]


def test_a_session_that_is_over_offers_no_way_on(desk):
    one = desk(as_told, "ends")
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 1
    assert "cannot be carried on" in flat(printed)
    assert "(1 of 9 speeches)" in flat(printed)
    assert "Carry on with:" not in printed
    assert len(load("a.json")["speeches"]) == 1


def test_stopped_by_hand_it_says_what_goes_on(desk, monkeypatch):
    one = desk()

    def stopped(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(printer, "notes", stopped)
    code, printed = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    assert code == 1
    assert "Whatever was still running there ends by itself, under the cap." in flat(printed)
    assert the_command(printed, "Carry on with:") == ["debate", "--resume", "a.json"]


def test_a_sitting_carried_on_keeps_its_road(desk):
    one = desk()
    one.run("debate", "--hosted", MOTION, "--max-cost", "0.02", "--out", "a.json")
    code, printed = one.run("debate", "--resume", "a.json", "--hosted", "--max-cost", "0.15")
    assert code == 2
    assert "--hosted" in printed


def test_a_local_sitting_is_still_carried_on_the_local_road(desk, personas):
    client = FakeClient(*[reply(f"Speech {n}.") for n in range(1, 10)])
    one = desk()
    code, _ = one.run("debate", MOTION, "--out", "a.json", "--max-cost", "0", client=client)
    assert code == 0
    code, _ = one.run("debate", MOTION, "--out", "b.json", client=client)
    assert code == 0
    assert load("b.json")["producer"]["runner"] == "local"
    assert "hosted" not in load("b.json")


# --- Counting -------------------------------------------------------------------------------------


@pytest.fixture
def docket(here):
    folder = here / "docket"
    folder.mkdir()
    real = Path(__file__).parents[1] / "docket" / "motions.md"
    (folder / "motions.md").write_bytes(real.read_bytes())
    from cbc import ruling

    return ruling.docket_motions(real.read_text(encoding="utf-8"))


def test_the_count_gives_what_the_plan_reports(desk, docket):
    one = desk([call("Broad", speech='It is so. [[0.1 "No such words"]]')], [call("Omnibus")])
    assert one.run("debate", "--hosted", docket[0], "--out", "1.json")[0] == 0
    one.api.usher = ()
    assert one.run("debate", "--hosted", docket[1], "--out", "2.json")[0] == 0
    code, printed = one.run("hosted", "count", "1.json", "2.json")
    assert code == 0
    first, second = load("1.json"), load("2.json")
    said = flat(printed)
    assert docket[0] in said and docket[1] in said
    cents = [one["hosted"]["cost_cents"] for one in (first, second)]
    assert "pointers at another speaker: 15 exact, 0 relocated, 0 unresolved" in said
    assert "at the motion or its own speech: 2 exact, 0 relocated, 1 unresolved" in said
    assert "at the motion or its own speech: 3 exact, 0 relocated, 0 unresolved" in said
    assert "9 of 9 speeches made, 0 declined; nobody was asked twice for 8 of them" in said
    assert "9 of 9 speeches made, 0 declined; nobody was asked twice for 9 of them" in said
    assert f"running time: {cents[0]} cents by Anthropic's own count, in whole cents" in said
    together = said.split("All 2 sittings together:")[1]
    assert "pointers at another speaker: 30 exact, 0 relocated, 0 unresolved" in together
    assert "at the motion or its own speech: 5 exact, 0 relocated, 1 unresolved" in together
    assert "the whole cents added up" in together
    assert "when it was last read" not in said
    assert "18 of 18 speeches made, 0 declined; nobody was asked twice for 17" in together
    assert f"{sum(cents)} cents" in together


def test_the_count_keeps_an_opponents_sentences_apart_from_the_rest(desk, docket):
    speech = (
        'Mine. [[2.1 "This is the opening of"]] The motion. [[0.1 "This house believes a good"]] '
        'Theirs. [[1.1 "This is the opening of"]] Lost. [[see above]] Nowhere. [[9.1 "No such"]]'
    )
    one = desk(*[as_told] * 3, [call("Cicero", speech=speech)])
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    record = load("1.json")
    for speech in record["speeches"]:
        if speech["n"] != 4:
            for part in speech["segments"]:
                part["pins"] = []
            record["hosted"]["marks"][speech["n"] - 1] = []
    save(record, "1.json")
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert "pointers at another speaker: 1 exact, 0 relocated, 2 unresolved" in said
    assert "at the motion or its own speech: 2 exact, 0 relocated, 0 unresolved" in said


def test_a_declined_speech_is_not_counted_as_made(desk, docket):
    one = desk([call("Broad", refuse=True)])
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert "8 of 9 speeches made, 1 declined; nobody was asked twice for 9 of them" in said
    assert "when it was last read" not in said, "the sitting is finished all the same"


def test_the_count_says_how_many_numbers_like_a_pointers_are_left_in_the_speeches(desk, docket):
    speech = 'So. [0.1 "This house"] And (0.1 "This\nhouse"). [[0.1 "This house believes a good"]]'
    one = desk([call("Broad", speech=speech)])
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert "numbers like a pointer's left in the speeches, not checked: 2" in said


def test_the_count_says_how_often_the_usher_added_to_its_message(desk, docket):
    one = desk([call("Broad", told="Take the floor and be brief.")])
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert "the usher added to its message: 1 time" in said


def test_the_count_says_how_much_was_written_beside_the_speeches(desk, docket):
    one = desk([call("Broad", note="I have the papers, so I begin.", after="One thing more.")])
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert "written beside the speeches, and no part of them: 2 times" in said
    record = load("1.json")
    del record["hosted"]["beside"]
    save(record, "1.json")
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert "written beside the speeches, and no part of them: not kept in this record" in said


def test_the_count_names_the_shortest_speech(desk, docket):
    one = desk([call("Broad", speech="I hold for it.")], [call("Cicero", refuse=True)])
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert "the shortest speech made: 4 words, Broad's opening" in said


def test_the_count_estimates_the_cost_from_the_tokens_and_the_running_time(desk, docket):
    one = desk()
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    hosted_part = load("1.json")["hosted"]
    used = hosted_part["usage"]
    tokens = (used["input_tokens"] * 0.10 + used["output_tokens"] * 0.50) / 1_000_000
    spent = tokens + hosted_part["active_seconds"] * 0.08 / 3600
    said = flat(one.run("hosted", "count", "1.json")[1])
    assert f"about ${spent:.4f} by the tokens and the time it ran" in said


def test_the_estimate_prices_the_usher_and_the_speakers_each_at_their_own_rate(desk, docket):
    one = desk(ready=False)
    sonnet = "claude-sonnet-5-6"
    one.run("hosted", "setup", "--model", sonnet)
    one.run("debate", "--hosted", docket[0], "--model", sonnet, "--out", "1.json")
    record = load("1.json")
    from cbc.pricing import sitting_cost

    speakers, _ = sitting_cost(record["speeches"])
    used, theirs = record["hosted"]["usage"], record["speeches"]
    usher = [
        used[k] - sum(s["usage"][k] for s in theirs) for k in ("input_tokens", "output_tokens")
    ]
    spent = speakers + (usher[0] * 0.10 + usher[1] * 0.50) / 1_000_000
    spent += record["hosted"]["active_seconds"] * 0.08 / 3600
    assert min(usher) > 0
    assert f"about ${spent:.4f} by the tokens" in flat(one.run("hosted", "count", "1.json")[1])


def test_the_count_sets_the_cost_beside_the_local_sitting(desk, docket, here):
    one = desk()
    client = FakeClient(*[reply(f"Speech {n}.") for n in range(1, 10)])
    one.run("debate", docket[0], "--model", HAIKU, "--out", "sittings/local.json", client=client)
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    record = json.loads(Path("sittings/local.json").read_text())
    from cbc.pricing import sitting_cost

    spent, _ = sitting_cost(record["speeches"])
    _, printed = one.run("hosted", "count", "1.json")
    assert f"the local sitting, sittings/local.json: about ${spent:.4f}" in flat(printed)


def test_without_a_local_sitting_like_it_the_count_says_so(desk, docket):
    one = desk()
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    _, printed = one.run("hosted", "count", "1.json")
    assert "no local sitting like it is in sittings/" in flat(printed)


UNLIKE = {
    "another model": lambda r: r["settings"].update(model="claude-sonnet-5-6"),
    "another effort": lambda r: r["settings"].update(effort="high"),
    "another motion": lambda r: r.update(motion=MOTION),
    "unfinished": lambda r: r["speeches"].pop(),
    "of the other kind": lambda r: r.update(provenance="live"),
    "handed a ruling": lambda r: r.update(book={"handed": "a ruling"}),
    "hosted too": lambda r: r.update(hosted={}),
    "begun later": lambda r: r.update(started="2027-01-09T10:00:00Z"),
    "with no listed price": lambda r: [s.update(model="claude-x") for s in r["speeches"]],
}


@pytest.mark.parametrize("change", UNLIKE.values(), ids=UNLIKE)
def test_a_sitting_unlike_it_is_never_the_one_beside_it(desk, docket, change):
    one = desk()
    client = FakeClient(*[reply(f"Speech {n}.") for n in range(1, 10)])
    one.run("debate", docket[0], "--model", HAIKU, "--out", "sittings/b.json", client=client)
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    other = json.loads(Path("sittings/b.json").read_text())
    change(other)
    other["started"] = other["started"].replace("2027-01-02", "2027-01-01")
    Path("sittings/a.json").write_text(json.dumps(other))
    _, printed = one.run("hosted", "count", "1.json")
    assert "the local sitting, sittings/b.json: about" in flat(printed)


def test_a_cost_nobody_counted_is_never_called_nothing(desk, docket):
    one = desk()
    for number in (0, 1):
        one.run("debate", "--hosted", docket[number], "--out", f"{number}.json")
    record = load("0.json")
    record["hosted"]["cost_cents"] = None
    save(record, "0.json")
    _, printed = one.run("hosted", "count", "0.json", "1.json")
    together = flat(printed).split("All 2 sittings together:")[1]
    assert "running time: not counted by Anthropic for every sitting" in together
    assert "not every one has a local sitting" in together


@pytest.mark.parametrize("part", ["usage", "active_seconds"])
def test_without_the_services_count_no_estimate_is_made(desk, docket, part):
    one = desk()
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    record = load("1.json")
    record["hosted"][part] = None
    save(record, "1.json")
    assert "; no estimate of it can be made here" in flat(one.run("hosted", "count", "1.json")[1])


def test_no_estimate_is_made_for_a_model_with_no_listed_price(desk, docket):
    one = desk()
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    record = load("1.json")
    record["speeches"][4]["model"] = "claude-x"
    save(record, "1.json")
    assert "; no estimate of it can be made here" in flat(one.run("hosted", "count", "1.json")[1])


def test_many_short_requests_are_never_priced_as_one_long_prompt(desk, docket):
    one = desk()
    one.run("debate", "--hosted", docket[0], "--out", "1.json")
    record = load("1.json")
    record["speeches"][0]["usage"]["input_tokens"] = 150_000
    used = record["hosted"]["usage"]
    used["input_tokens"] = 600_000
    save(record, "1.json")
    spent = (600_000 * 0.10 + used["output_tokens"] * 0.50) / 1_000_000
    spent += record["hosted"]["active_seconds"] * 0.08 / 3600
    assert f"about ${spent:.4f} by the tokens" in flat(one.run("hosted", "count", "1.json")[1])


def test_what_is_in_no_count_is_listed_apart_with_its_reason(desk, docket):
    one = desk()
    client = FakeClient(*[reply(f"Speech {n}.") for n in range(1, 10)])
    later = datetime(2027, 1, 3, 10, 0, 0, tzinfo=UTC)
    one.run("debate", "--hosted", docket[0], "--out", "later.json", now=later)
    one.run("debate", "--hosted", docket[0], "--out", "first.json")
    one.run("debate", "--hosted", MOTION, "--out", "trial.json")
    one.run("debate", docket[1], "--out", "local.json", client=client)
    names = ["later.json", "first.json", "trial.json", "local.json", "gone.json"]
    code, printed = one.run("hosted", "count", *names)
    assert code == 0
    counted, apart = printed.split("In no count:")
    assert "first.json" in counted and "later.json" not in counted
    apart = flat(apart)
    assert "later.json: an earlier sitting on its motion is counted" in apart
    assert "trial.json: its motion is not on the docket" in apart
    assert "local.json: it was held on the local road" in apart
    assert "gone.json: " in apart


def test_an_unfinished_sitting_is_counted_too(desk, docket):
    one = desk()
    one.run("debate", "--hosted", docket[0], "--max-cost", "0.02", "--out", "1.json")
    made = len(load("1.json")["speeches"])
    _, printed = one.run("hosted", "count", "1.json")
    assert f"{made} of 9 speeches made, 0 declined" in flat(printed)
    assert "when it was last read" in flat(printed)


def test_without_the_docket_it_says_where_to_run_the_count_from(desk):
    code, printed = desk().run("hosted", "count", "1.json")
    assert code == 2
    assert flat(printed).endswith("Run this from the folder that holds docket/motions.md.")


def test_a_count_of_nothing_says_so(desk, docket):
    code, printed = desk().run("hosted", "count", "gone.json")
    assert code == 1
    assert "No sitting that counts" in printed


# --- The other commands read it as any other -----------------------------------------------------


def test_verify_and_replay_read_a_hosted_record_as_any_other(desk):
    one = desk()
    _, held = one.run("debate", "--hosted", MOTION, "--out", "a.json")
    code, printed = one.run("verify", "a.json")
    assert code == 0
    assert "the record holds: 18 pins checked (18 exact, 0 relocated)" in flat(printed)
    code, printed = one.run("replay", "a.json")
    assert code == 0
    assert printed.strip() in held


def test_a_hosted_sitting_is_judged_as_any_other(desk):
    one = desk()
    one.run("debate", "--hosted", MOTION, "--out", "a.json")
    code, printed = one.run(
        "judge", "a.json", "--out", "a.ruling.json", client=JudgeServer(then=consistent).client()
    )
    assert code == 0, printed
    assert one.run("ruling", "a.ruling.json")[0] == 0
