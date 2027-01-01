"""The hosted agents: the words they are given, and setting them up once and only once."""

import re

import pytest

from cbc import agents, chair, pointers
from cbc.seats import SEATS, charter

HAIKU = "claude-haiku-5-5"


def set_up(client, personas, model=HAIKU, effort="medium"):
    return agents.set_up(client, model, effort, personas)


def find(client, personas, model=HAIKU, effort="medium"):
    return agents.find(client, model, effort, personas)


def made(api, kind):
    return api.sent("POST", f"/v1/{kind}")


# --- Setting up -------------------------------------------------------------------------------


def test_before_it_is_set_up_nothing_is_found_and_nothing_is_made(hosted, hosted_client, personas):
    with pytest.raises(agents.NotSetUp, match="Broad, Cicero, Omnibus, Usher"):
        find(hosted_client, personas)
    assert {kept["method"] for kept in hosted.requests} == {"GET"}


def test_setting_up_makes_one_environment_and_four_agents(hosted, hosted_client, personas):
    company, news = set_up(hosted_client, personas)
    assert [body["name"] for body in made(hosted, "environments")] == ["cbc-chamber"]
    assert [body["name"] for body in made(hosted, "agents")] == [*SEATS, "Usher"]
    assert news.made == ["the environment", *SEATS, "Usher"]
    assert news.changed == []
    assert find(hosted_client, personas) == company


def test_the_environment_can_reach_nothing(hosted, hosted_client, personas):
    set_up(hosted_client, personas)
    [environment] = made(hosted, "environments")
    assert environment["config"] == {
        "type": "cloud",
        "networking": {
            "type": "limited",
            "allowed_hosts": [],
            "allow_package_managers": False,
            "allow_mcp_servers": False,
        },
    }


def test_each_speaker_has_its_character_the_charter_and_one_tool(hosted, hosted_client, personas):
    set_up(hosted_client, personas)
    for body, seat in zip(made(hosted, "agents"), SEATS, strict=False):
        assert body["model"] == {"id": HAIKU, "effort": "medium"}
        assert body["system"] == personas[seat] + agents.hosted_charter(seat)
        assert [tool["type"] for tool in body["tools"]] == ["custom"]
        assert body["tools"][0]["name"] == "take_the_floor"
        assert body["tools"][0]["input_schema"] == {"type": "object", "properties": {}}
        assert "multiagent" not in body


def test_the_usher_may_call_the_three_speakers_and_do_nothing_else(hosted, hosted_client, personas):
    set_up(hosted_client, personas)
    usher = made(hosted, "agents")[-1]
    speakers = [agent for agent in hosted.agents.values() if agent["name"] in SEATS]
    assert usher["model"]["id"] == HAIKU
    assert usher["tools"] == []
    assert usher["multiagent"] == {
        "type": "multiagent_20261001",
        "subagents": {
            "type": "enabled",
            "predefined_agents": [
                {"type": "agent", "id": speaker["id"], "version": 1} for speaker in speakers
            ],
            "inline_agents": {"type": "disabled"},
        },
        "workflows": {"type": "disabled"},
        "advisor": {"type": "disabled"},
    }


def test_setting_up_again_makes_and_changes_nothing(hosted, hosted_client, personas):
    first, _ = set_up(hosted_client, personas)
    before = len(hosted.requests)
    again, news = set_up(hosted_client, personas)
    assert again == first
    assert news == agents.News([], [])
    assert {kept["method"] for kept in hosted.requests[before:]} == {"GET"}


def test_a_set_up_that_was_cut_short_is_finished_by_the_next(hosted, hosted_client, personas):
    from anthropic import APIStatusError

    hosted.refuse[("POST", "/v1/agents")] = (400, "invalid_request_error", "no")
    with pytest.raises(APIStatusError):
        set_up(hosted_client, personas)
    _, news = set_up(hosted_client, personas)
    assert news.made == [*SEATS, "Usher"]
    assert len(hosted.environments) == 1


def test_changed_words_give_the_same_agent_a_new_version(hosted, hosted_client, personas):
    first, _ = set_up(hosted_client, personas)
    personas["Cicero"] += "He has read the law.\n"
    with pytest.raises(agents.NotSetUp, match="Cicero"):
        find(hosted_client, personas)
    second, news = set_up(hosted_client, personas)
    assert news == agents.News([], ["Cicero", "Usher"])
    assert len(hosted.agents) == 4, "an agent can never be deleted, so none is made twice"
    assert (second.usher, second.version) == (first.usher, 2)
    versions = {agent["name"]: agent["version"] for agent in hosted.agents.values()}
    assert versions == {"Broad": 1, "Cicero": 2, "Omnibus": 1, "Usher": 2}
    usher = hosted.agents[second.usher]
    pinned = usher["multiagent"]["subagents"]["predefined_agents"]
    assert [agent["version"] for agent in pinned] == [1, 2, 1]


def test_a_sitting_on_another_model_or_effort_needs_agents_of_its_own(
    hosted, hosted_client, personas
):
    first, _ = set_up(hosted_client, personas)
    with pytest.raises(agents.NotSetUp):
        find(hosted_client, personas, effort="high")
    other, news = set_up(hosted_client, personas, model="claude-fable-5-2")
    assert news.made == [*SEATS, "Usher"], "the environment is shared"
    assert other.environment == first.environment
    assert other.usher != first.usher
    assert find(hosted_client, personas) == first
    assert made(hosted, "agents")[-1]["model"]["id"] == HAIKU, "the usher stays a small model"


def test_the_agents_are_found_among_many_others(hosted, hosted_client, personas):
    first, _ = set_up(hosted_client, personas)
    for number in range(45):
        hosted_client.beta.agents.create(model=HAIKU, name=f"Broad {number}")
        hosted_client.beta.environments.create(name=f"other-{number}")
    hosted_client.beta.agents.create(model=HAIKU, name="Broad", metadata={"cbc": "Broad"})
    assert find(hosted_client, personas) == first
    assert set_up(hosted_client, personas)[1] == agents.News([], [])


@pytest.mark.parametrize(
    "changed",
    [
        {"system": "You are someone else."},
        {"model": {"id": "claude-sonnet-5-6", "effort": {"type": "medium"}}},
        {"model": {"id": HAIKU, "effort": {"type": "low"}}},
    ],
    ids=["words", "model", "effort"],
)
def test_an_agent_changed_by_hand_in_the_console_is_put_right(
    hosted, hosted_client, personas, changed
):
    set_up(hosted_client, personas)
    broad = next(agent for agent in hosted.agents.values() if agent["name"] == "Broad")
    broad |= changed | {"version": 2}
    with pytest.raises(agents.NotSetUp, match="Broad"):
        find(hosted_client, personas)
    _, news = set_up(hosted_client, personas)
    assert news == agents.News([], ["Broad", "Usher"])
    assert broad["system"] == personas["Broad"] + agents.hosted_charter("Broad")
    assert broad["model"]["id"] == HAIKU and broad["model"]["effort"] == {"type": "medium"}


def test_an_archived_agent_is_made_again(hosted, hosted_client, personas):
    set_up(hosted_client, personas)
    broad = next(agent for agent in hosted.agents.values() if agent["name"] == "Broad")
    broad["archived_at"] = "2027-01-03T00:00:00Z"
    _, news = set_up(hosted_client, personas)
    assert news == agents.News(["Broad"], ["Usher"])


# --- The fixed words --------------------------------------------------------------------------


def parts(words):
    return words.strip("\n").split("\n\n")


def test_the_hosted_charter_keeps_what_does_not_change_word_for_word():
    for seat in SEATS:
        local, here = parts(charter(seat)), parts(agents.hosted_charter(seat))
        assert set(local) & set(here) == {
            "## The chamber",
            next(part for part in local if part.startswith("You hold the seat")),
            next(part for part in local if part.startswith("Speak to the house")),
            next(part for part in local if part.startswith("Your speech is shown")),
        }


def test_the_marks_the_charter_shows_can_be_read():
    shown = re.findall(r"\[\[(.*?)\]\]", agents.hosted_charter("Broad"))
    assert [pointers.read(mark) for mark in shown] == [
        (3, 5, 5, "A map is only a"),
        (3, 5, 7, "A map is only a"),
    ]


def test_the_charter_gives_the_reports_the_usher_waits_for():
    for seat in SEATS:
        words = agents.hosted_charter(seat)
        assert "I have spoken." in words
        assert "I am waiting." in words
        assert f"You hold the seat of {seat} in the CBC" in words


def test_the_usher_is_told_who_speaks_next_and_told_so_again_in_other_words():
    first = agents.ask(4, "Cicero", 1)
    again = agents.ask(4, "Cicero", 2)
    assert "Cicero" in first and "Cicero" in again and first != again
    assert len({agents.ask(n, seat, 1) for n, (seat, _) in enumerate(chair.order(), 1)}) == 9


def test_the_checksum_moves_with_any_of_the_fixed_words(monkeypatch):
    now = agents.words_sha256()
    assert re.fullmatch(r"[0-9a-f]{64}", now)
    assert agents.words_sha256() == now
    for name, words in agents.FIXED.items():
        monkeypatch.setitem(agents.FIXED, name, words + " ")
        assert agents.words_sha256() != now, name
        monkeypatch.setitem(agents.FIXED, name, words)


def test_the_checksum_moves_with_the_chairs_calls_and_the_local_charter(monkeypatch):
    now = agents.words_sha256()
    monkeypatch.setitem(chair.WORDS, "closing", 121)
    assert agents.words_sha256() != now
    monkeypatch.setitem(chair.WORDS, "closing", 120)
    assert agents.words_sha256() == now
    monkeypatch.setattr(agents, "charter", lambda seat: charter(seat).replace("plain text", "text"))
    assert agents.words_sha256() != now


def everything_an_agent_is_sent(personas):
    """All of it but the character files and the papers, whose words are the record's own."""
    speakers = agents.speakers(HAIKU, "medium", dict.fromkeys(SEATS, ""))
    usher = agents.usher([{"id": "", "version": 1}])
    shared = {part for seat in SEATS for part in parts(charter(seat))}
    return [
        *(part for one in speakers for part in parts(one["system"]) if part not in shared),
        *(speaker["description"] for speaker in speakers),
        speakers[0]["tools"][0]["description"],
        usher["system"],
        agents.ask(4, "Cicero", 1),
        agents.ask(4, "Cicero", 2),
        agents.wait(),
        agents.already_spoken(),
        agents.one_to_a_seat(),
        agents.paper_title(0, None),
        agents.paper_title(3, {"seat": "Omnibus", "round": "opening"}),
    ]


def test_every_fixed_word_an_agent_is_sent_is_under_the_checksum(monkeypatch, personas):
    for name in agents.FIXED:
        monkeypatch.setitem(agents.FIXED, name, "~")
    assert set(everything_an_agent_is_sent(personas)) == {"~"}


def test_no_fixed_word_is_kept_that_no_agent_is_sent(monkeypatch, personas):
    now = everything_an_agent_is_sent(personas)
    for name, words in agents.FIXED.items():
        monkeypatch.setitem(agents.FIXED, name, "~")
        assert everything_an_agent_is_sent(personas) != now, name
        monkeypatch.setitem(agents.FIXED, name, words)


def test_the_stand_in_refuses_a_request_without_the_beta_header(hosted, hosted_client):
    from anthropic import NotFoundError

    with pytest.raises(NotFoundError):
        hosted_client.get("/v1/agents", cast_to=object)


@pytest.mark.parametrize(
    "said",
    [
        "Take the floor.",
        " take the\nfloor ",
        '"Take the floor."',
        "**Take the floor!**",
        "“Take the floor.”",
    ],
)
def test_the_word_is_passed_in_whatever_marks_it_stands(said):
    assert agents.is_the_word_passed(said)


@pytest.mark.parametrize(
    "said",
    ["Take the floor, please.", "The Chair says: Take the floor.", "Take a floor.", "", "..."],
)
def test_a_word_more_or_a_word_less_is_not_what_the_usher_was_told_to_say(said):
    assert not agents.is_the_word_passed(said)
