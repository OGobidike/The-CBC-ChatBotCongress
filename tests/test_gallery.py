"""The gallery: the web page that `cbc gallery` makes out of the records, and what may stop it."""

import json
import os
import re
import shutil
import subprocess
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from book_standin import cbc, flat
from conftest import blank_record, committed_records, speech
from hatchling.builders.wheel import WheelBuilder
from test_wording import CLAIMS_TOO_MUCH

from cbc import gallery, precedent
from cbc.chair import order
from cbc.judge import sha256
from cbc.pointers import words_of
from cbc.record import count_checks, paper_sentences, pins_of, save

ROOT = Path(__file__).resolve().parent.parent
FIRST = "first-sitting-fable-5-2"


def squeezed(text):
    return "".join(text.split())


@pytest.fixture(scope="module")
def repository(tmp_path_factory):
    """A copy of everything the gallery is made from. It is read by many tests, so none may
    change it: see `changed`."""
    root = tmp_path_factory.mktemp("repository")
    for path in committed_records():
        there = root / path.relative_to(ROOT)
        there.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, there)
    for folder in ("book", "rulings", "findings"):
        shutil.copytree(ROOT / folder, root / folder)
    return root


@pytest.fixture(scope="module")
def made(repository):
    return gallery.make(repository)


@pytest.fixture(scope="module")
def records():
    return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in committed_records()}


@pytest.fixture(scope="module")
def debates(made):
    return {
        Path(name).stem: json.loads(data)
        for name, data in made.files.items()
        if name.startswith("d/")
    }


@pytest.fixture
def changed(repository, tmp_path):
    """A copy that a test may spoil."""
    return shutil.copytree(repository, tmp_path / "changed")


def rewrite(path, change):
    held = json.loads(path.read_text(encoding="utf-8"))
    change(held)
    path.write_text(json.dumps(held, ensure_ascii=False), encoding="utf-8")


# --- A speech, cut into the pieces the page lights ---------------------------------------------


def test_the_pieces_of_a_speech_are_the_speech(fixed_record):
    for said in fixed_record["speeches"]:
        pieces, quotes = gallery.pieces(said)
        assert "".join(text for text, _, _ in pieces) == "".join(
            segment["text"] for segment in said["segments"]
        )
        assert len(quotes) == sum(bool(segment["pins"]) for segment in said["segments"])


def test_each_piece_knows_its_sentence_and_each_quote_its_passage(fixed_record):
    for said in fixed_record["speeches"]:
        pieces, _ = gallery.pieces(said)
        for number, sentence in enumerate(said["sentences"]):
            mine = "".join(text for text, at, _ in pieces if at == number)
            assert squeezed(mine) == squeezed(sentence)
        passages = [segment["text"] for segment in said["segments"] if segment["pins"]]
        for number, passage in enumerate(passages):
            assert "".join(text for text, _, q in pieces if q == number) == passage


def test_the_gold_before_a_hosted_pointer_is_the_last_sentence_only(debates, records):
    """A hosted speaker writes its pointer after the words it goes with, and nothing says where
    those words begin. So the page lights the sentence the pointer stands in, and no more."""
    shorter = 0
    for name, record in records.items():
        hosted = record["producer"]["runner"] == "hosted"
        for said, shown in zip(record["speeches"], debates[name]["speeches"], strict=True):
            passages = [segment["text"] for segment in said["segments"] if segment["pins"]]
            for number, passage in enumerate(passages):
                mine = [(text, at) for text, at, q in shown["pieces"] if q == number]
                gold = "".join(text for text, _ in mine)
                if not hosted:
                    assert gold == passage
                    continue
                assert passage.endswith(gold) and gold.strip()
                assert len({at for text, at in mine if text.strip()}) == 1
                shorter += len(gold.strip()) < len(passage.strip())
    assert shorter > 100


def test_gold_words_that_are_the_speakers_own_are_marked_so(debates):
    """A speaker may point at a sentence and put it in other words. The page then says so, or a
    visitor would take the gold words for the ones that were checked."""
    own, other = Counter(), Counter()
    for debate in debates.values():
        for said in debate["speeches"]:
            for number, places in enumerate(said["quotes"]):
                gold = "".join(text for text, _, q in said["pieces"] if q == number)
                sources = [
                    paper_on_the_page(debate, place["paper"])[place["first"] : place["last"]]
                    for place in places
                ]
                one, *rest = (" ".join(words_of(text)) for text in (gold, *map(" ".join, sources)))
                held = any(f" {one} " in f" {it} " or f" {it} " in f" {one} " for it in rest)
                assert [place.get("own", False) for place in places] == [not held] * len(places)
                (other if held else own)[debate["hosted"]] += 1
    assert (own[False], other[False]) == (22, 730)
    assert own[True] > 150 and own[True] + other[True] == 170


def test_a_quote_keeps_how_well_it_checked(fixed_record):
    found = Counter()
    for said in fixed_record["speeches"]:
        _, quotes = gallery.pieces(said)
        for quote in quotes:
            for place in quote:
                found[place["check"]] += 1
                # Words that are not where they were said to be are shown as the speaker's
                # pointer gave them, so the page never puts other words in their place.
                assert ("words" in place) is (place["check"] != "exact")
    assert found == {"exact": 5, "relocated": 1, "unresolved": 2}


def test_a_speech_that_was_declined_has_no_pieces_and_says_so(personas):
    record = blank_record(personas) | {"provenance": "live"}
    record["speeches"] = [speech(1, "Broad", "opening", [], state="declined")]
    [said] = gallery.a_debate("one", record)["speeches"]
    assert (said["state"], said["pieces"], said["quotes"]) == ("declined", [], [])


# --- The whole gallery, made from the real records ----------------------------------------------


def test_every_debate_in_the_repository_is_in_it(made, debates, records):
    assert set(debates) == set(records)
    assert made.debates == len(records)
    assert made.left_out == []


def test_every_quote_leads_to_the_words_the_record_holds(debates, records):
    seen = 0
    for name, record in records.items():
        for said, shown in zip(record["speeches"], debates[name]["speeches"], strict=True):
            places = [place for quote in shown["quotes"] for place in quote]
            for held, place in zip(pins_of(said), places, strict=True):
                seen += 1
                assert {key: value for key, value in place.items() if key != "own"} == {
                    "paper": held["paper"],
                    "first": held["first"],
                    "last": held["last"],
                    "check": "exact",
                }
                there = paper_on_the_page(debates[name], place["paper"])
                words = "".join(there[place["first"] : place["last"]])
                assert squeezed(words) == squeezed(held["words"])
    assert seen == sum(sum(count_checks(record).values()) for record in records.values())


def paper_on_the_page(debate, paper):
    """The sentences of a paper, put together from what the page is given and nothing else."""
    if paper == 0:
        return debate["motion_sentences"]
    if paper == "ruling":
        return debate["past"]
    said = {}
    for text, at, _ in debate["speeches"][paper - 1]["pieces"]:
        if at >= 0:
            said[at] = said.get(at, "") + text
    return [said[at] for at in sorted(said)]


def test_the_counts_are_the_records_own(made, debates, records):
    counts = Counter()
    for name, record in records.items():
        mine = count_checks(record)
        counts.update(mine)
        assert debates[name]["counts"] == {"pointers": sum(mine.values()), "exact": mine["exact"]}
    assert made.pointers == sum(counts.values())
    assert made.exact == counts["exact"]


def test_a_debate_says_who_played_the_speakers(debates):
    assert debates[FIRST]["line"] == (
        "Claude Fable 5.2 plays all three speakers. 9 speeches, 33 pointers, every one exact."
    )


def test_a_trial_says_what_was_left_unchecked(debates):
    """The README says it of the first trial, so the page may not leave it out."""
    line = debates["hosted-trial-haiku-5-5"]["line"]
    assert line.endswith(
        "18 pointers, every one exact. 3 more numbers look like pointers written in another "
        "form, and nothing checked them."
    )
    assert [name for name, one in debates.items() if "nothing checked" in one["line"]] == [
        "hosted-trial-haiku-5-5"
    ]


def test_a_line_never_calls_every_pointer_exact_when_one_is_not(fixed_record):
    line = gallery.a_debate("one", fixed_record)["line"]
    assert line == (
        "Claude Haiku 5.5 and Some Other Model play the speakers. 4 speeches, 8 pointers. 5 are "
        "exact, 1 stands elsewhere in the same paper and 2 were not found."
    )


def test_each_ruling_is_the_one_the_book_entered(repository, debates):
    entries = [precedent.entry_of(case) for _, case in precedent.load(repository / "book")]
    judged = {name for name, debate in debates.items() if debate["judge"]}
    assert judged == {Path(entry["record"]["file"]).stem for entry in entries}
    for entry in entries:
        shown = debates[Path(entry["record"]["file"]).stem]
        sheet = json.loads((repository / entry["ruling"]["file"]).read_text(encoding="utf-8"))
        assert [one["who"] for one in shown["judge"]] == [
            one["speaker"] for one in entry["rulings"]
        ]
        assert [one["why"] for one in shown["judge"]] == [
            one["answer"]["deciding_reason"] for one in sheet["rulings"]
        ]
        assert shown["house"]["holds"] == entry["holds"]


def test_a_ruling_on_a_denial_is_shown_on_the_question_too(repository, debates, page):
    """To hold against "no more than" is to hold for "more than". The list says every ruling on
    the question as it was first worded, or its rows could not be compared."""
    denied = 0
    for _, case in precedent.load(repository / "book"):
        entry = precedent.entry_of(case)
        name = Path(entry["record"]["file"]).stem
        house = debates[name]["house"]
        first = precedent.entry_of(
            precedent.case_named(
                [c for _, c in precedent.load(repository / "book")], entry["question"]
            )
        )
        other = {"for": "against", "against": "for", None: None}[entry["holds"]]
        assert house["on_question"] == (other if entry["turned"] else entry["holds"])
        assert house["question"] == (first["motion"] if entry["turned"] else None)
        kind, said = re.search(
            rf'<a class="cell ([a-z]+)" href="#{name}"><b>(.*?)</b>', page
        ).groups()
        assert kind == (house["on_question"] or "nothing")
        assert said == (house["on_question"] or "settled nothing").capitalize()
        denied += entry["turned"]
    assert denied == 10


def test_why_a_debate_settled_nothing_is_told_in_plain_words(debates):
    told = {name: debate["house"]["why"] for name, debate in debates.items() if debate["house"]}
    assert {name: why for name, why in told.items() if why} == {
        "opening-2-haiku-5-5": "the judge was not sure which side its chosen speaker had argued",
        "round-1-question-1-unseen-haiku-5-5": "the speaker it named argued neither side",
        "round-1-question-5-unseen-haiku-5-5": "asked again with nothing changed, the judge named "
        "someone else",
        "round-1-question-6-handed-haiku-5-5": "when every seat moved, the judge named "
        "someone else",
    }


def test_the_seats_move_for_the_second_ruling_and_go_back_for_the_third(debates):
    """The page says so in words, so it has to be so in every ruling it shows."""
    for debate in debates.values():
        if debate["judge"]:
            first, second, third = [one["key"] for one in debate["judge"]]
            assert first == third != second


def test_each_score_stands_under_the_speaker_who_had_that_seat(repository, debates):
    sheet = json.loads(
        (repository / f"rulings/{FIRST}.claude-opus-5-6.json").read_text(encoding="utf-8")
    )
    for shown, held in zip(debates[FIRST]["judge"], sheet["rulings"], strict=True):
        for seat, name in held["key"].items():
            given = held["answer"]["seats"][seat]
            assert shown["scores"][name] == [
                [given[line]["score"], given[line]["reason"]]
                for line in ("clash", "reasoning", "evidence", "fairness", "clarity")
            ]


def test_the_facts_are_the_clerks_and_my_own_reading_stands_beside_one(debates):
    with_facts = {name for name, debate in debates.items() if debate["facts"]}
    assert with_facts == {FIRST, "first-sitting-haiku-5-5"}
    read = [fact for fact in debates[FIRST]["facts"] if "mine" in fact]
    [fact] = read
    assert fact["verdict"] == "contradicted"
    note = (ROOT / f"findings/{FIRST}.read.md").read_text(encoding="utf-8")
    assert fact["claim"] in note
    assert "I side with Cicero" in note and "I side with Cicero" in fact["mine"]
    for name in with_facts:
        assert all(
            re.match("https?://", url)
            for fact in debates[name]["facts"]
            for _, url in fact["pages"]
        )


def test_only_a_web_address_becomes_a_link(records):
    sheet = json.loads(
        (ROOT / f"findings/{FIRST}.claude-haiku-5-5.json").read_text(encoding="utf-8")
    )
    pages = sheet["claims"][0]["finding"]["pages"]
    web = [page["url"] for page in pages]
    pages.append(pages[0] | {"url": "javascript:alert(1)"})
    shown = gallery.a_debate(FIRST, records[FIRST], facts=sheet)["facts"][0]
    assert [url for _, url in shown["pages"]] == web


def test_the_list_marks_every_debate_nobody_judged(debates, page):
    unjudged = {name for name, debate in debates.items() if not debate["judge"]}
    assert len(unjudged) == 8
    marked = re.findall(r'<a class="cell unjudged" href="#([^"]+)"><b>Not judged</b>', page)
    assert sorted(marked) == sorted(unjudged)


def test_the_page_is_told_which_debates_were_hosted(debates, records):
    """Nobody judged a hosted debate, and the page says why."""
    hosted = {name for name, one in records.items() if one["producer"]["runner"] == "hosted"}
    assert {name for name, debate in debates.items() if debate["hosted"]} == hosted
    assert all(not debates[name]["judge"] for name in hosted) and len(hosted) == 8


def test_a_motion_is_written_as_text(personas):
    record = blank_record(personas, motion="This house prefers <b>bold</b> words & signs.")
    one = gallery._Debate("one", "one.json", record, {"house": None}, None, None)
    row = gallery._rows([one], [])
    assert "<h3>This house prefers &lt;b&gt;bold&lt;/b&gt; words &amp; signs.</h3>" in row


def test_the_count_of_exact_pointers_is_never_rounded_up():
    told = gallery._all_exact(924, 924, 35)
    assert told == "That is so for all 924 pointers in the 35 debates."
    told = gallery._all_exact(1924, 1923, 35)
    assert told == "That is so for 1,923 of the 1,924 pointers in the 35 debates."


def test_the_note_taken_for_a_speech_says_what_it_is(debates):
    noted = {
        (name, number)
        for name, debate in debates.items()
        for number, said in enumerate(debate["speeches"], start=1)
        if "note" in said
    }
    assert noted == {("hosted-5-haiku-5-5", 1)}
    page = (ROOT / "docs/hosted-5-left-out.md").read_text(encoding="utf-8")
    said = debates["hosted-5-haiku-5-5"]["speeches"][0]
    assert "".join(text for text, _, _ in said["pieces"]).strip() in page


def test_the_past_ruling_is_shown_only_where_speakers_were_handed_it(debates, records):
    for name, record in records.items():
        handed = bool(record.get("book") and record["book"]["handed"])
        assert ("past" in debates[name]) is handed, name
        if handed:
            assert debates[name]["past"] == paper_sentences(record, "ruling")


def test_every_debate_has_the_speeches_of_a_debate_in_their_order(debates):
    for debate in debates.values():
        assert [(said["who"], said["round"]) for said in debate["speeches"]] == order()


def test_making_it_twice_gives_the_same_bytes(repository, made):
    assert gallery.make(repository).files == made.files


# --- What stops it, and what is left out --------------------------------------------------------


def spoil_a_sentence(root):
    rewrite(
        root / f"sittings/{FIRST}.json",
        lambda held: held["speeches"][1]["sentences"].__setitem__(0, "Something else."),
    )


def spoil_a_ruling(root):
    rewrite(
        root / f"rulings/{FIRST}.claude-opus-5-6.json",
        lambda held: held["rulings"][0]["key"].update(A="Broad", B="Broad"),
    )


def spoil_a_ruling_and_take_its_checksum_again(root):
    """The Book then agrees with the file, so only the check of the ruling itself is left."""
    path = root / f"rulings/{FIRST}.claude-opus-5-6.json"
    before = sha256(path.read_bytes())
    spoil_a_ruling(root)
    after = sha256(path.read_bytes())
    for case in (root / "book").glob("*.json"):
        held = case.read_text(encoding="utf-8")
        case.write_text(held.replace(before, after), encoding="utf-8")


def call_two_records_by_one_name(root):
    (root / "sittings/again").mkdir()
    shutil.copy(root / f"sittings/{FIRST}.json", root / "sittings/again")


def spoil_a_finding(root):
    rewrite(
        root / f"findings/{FIRST}.claude-haiku-5-5.json",
        lambda held: held["claims"][0]["finding"].update(verdict="supported-ish"),
    )


def spoil_the_book(root):
    rewrite(
        root / "book/case-002.json",
        lambda held: held["versions"][0]["entry"].update(holds="against"),
    )


def take_a_ruling_away(root):
    (root / f"rulings/{FIRST}.claude-opus-5-6.json").unlink()


def take_a_record_away(root):
    (root / "sittings/opening-2-haiku-5-5.json").unlink()


def put_marks_in_a_round(root):
    """`verify` leaves the name of a round alone, and the page would write it into itself."""
    rewrite(
        root / "sittings/hosted-trial-haiku-5-5.json",
        lambda held: held["speeches"][0].update(round="<img src=x>"),
    )


def add_a_stand_in(root):
    rewrite(
        root / f"sittings/{FIRST}.json",
        lambda held: held.update(provenance="stand-in"),
    )


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (spoil_a_sentence, f"sittings/{FIRST}.json"),
        (spoil_a_ruling, f"rulings/{FIRST}.claude-opus-5-6.json"),
        (
            spoil_a_ruling_and_take_its_checksum_again,
            f"rulings/{FIRST}.claude-opus-5-6.json does not hold",
        ),
        (call_two_records_by_one_name, f"Two records are called {FIRST}.json"),
        (spoil_a_finding, f"findings/{FIRST}.claude-haiku-5-5.json"),
        (spoil_the_book, "case-002"),
        (take_a_ruling_away, f"rulings/{FIRST}.claude-opus-5-6.json"),
        (take_a_record_away, "sittings/opening-2-haiku-5-5.json"),
        (add_a_stand_in, "stand-in"),
        (put_marks_in_a_round, "sittings/hosted-trial-haiku-5-5.json"),
    ],
    ids=lambda given: getattr(given, "__name__", ""),
)
def test_a_file_that_does_not_hold_stops_it_by_name(changed, spoil, said):
    spoil(changed)
    with pytest.raises(ValueError) as stopped:
        gallery.make(changed)
    assert said in str(stopped.value)


def test_a_debate_that_stopped_early_is_left_out_by_name(changed, personas):
    record = blank_record(personas, model="claude-haiku-5-5") | {"provenance": "live"}
    record["speeches"] = [speech(1, "Broad", "opening", ["Hello."], ("Hello.",))]
    save(record, changed / "sittings/stopped.json")
    made = gallery.make(changed)
    assert made.left_out == ["sittings/stopped.json: it stopped after 1 of its 9 speeches"]
    assert "d/stopped.json" not in made.files


def test_a_ruling_that_is_not_in_the_book_is_left_out_by_name(changed):
    there = changed / f"rulings/{FIRST}.claude-opus-5-6.json"
    (changed / "rulings/again.json").write_bytes(there.read_bytes() + b"\n")
    assert gallery.make(changed).left_out == ["rulings/again.json: it is not in the Book yet"]


def test_an_empty_folder_says_where_to_run_it(tmp_path):
    with pytest.raises(ValueError, match="no record"):
        gallery.make(tmp_path)


# --- The command --------------------------------------------------------------------------------


def run(root, monkeypatch, *args):
    monkeypatch.chdir(root)
    return cbc("gallery", *args)


def held(folder):
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_the_command_writes_the_whole_site(repository, made, tmp_path, monkeypatch):
    site = tmp_path / "new" / "site"
    code, printed = run(repository, monkeypatch, site)
    assert code == 0
    assert held(site) == made.files
    said = flat(printed)
    assert "35 debates with 924 pointers, and every one is exact" in said
    assert f"\nLook at it with: uv run python -m http.server --directory {site}\n" in printed
    assert "http://localhost:8000" in said
    assert max(len(line) for line in printed.splitlines() if str(site) not in line) <= 78


def test_it_writes_over_nothing_unless_told_to(repository, made, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("mine")
    (tmp_path / "notes.txt").write_text("mine too")
    code, printed = run(repository, monkeypatch, tmp_path)
    assert code == 2
    assert "--over" in printed
    assert held(tmp_path) == {"index.html": b"mine", "notes.txt": b"mine too"}
    code, _ = run(repository, monkeypatch, tmp_path, "--over")
    assert code == 0
    assert held(tmp_path) == made.files | {"notes.txt": b"mine too"}


@pytest.mark.parametrize("folder", [".", "sittings", "sittings/new", "book", "rulings", "src/cbc"])
@pytest.mark.parametrize("over", [[], ["--over"]], ids=["", "over"])
def test_it_never_writes_into_what_it_is_made_from(changed, monkeypatch, folder, over):
    """One page written into sittings/ would stop every page after it."""
    before = held(changed)
    code, printed = run(changed, monkeypatch, folder, *over)
    assert code == 2
    assert "made from" in flat(printed) and "such as site" in flat(printed)
    assert held(changed) == before


def test_something_in_the_way_is_said_before_anything_is_written(repository, tmp_path, monkeypatch):
    (tmp_path / "fonts").write_text("a file where a folder should be")
    code, printed = run(repository, monkeypatch, tmp_path, "--over")
    assert code == 1
    assert "could not be written" in flat(printed) and "fonts" in printed
    assert set(held(tmp_path)) == {"fonts"}
    (tmp_path / "fonts").unlink()
    (tmp_path / "style.css").mkdir()
    code, printed = run(repository, monkeypatch, tmp_path, "--over")
    assert code == 1
    assert "style.css" in printed and held(tmp_path) == {}


def test_a_fault_writes_nothing(changed, tmp_path, monkeypatch):
    spoil_a_sentence(changed)
    code, printed = run(changed, monkeypatch, tmp_path / "site")
    assert code == 1
    assert f"sittings/{FIRST}.json" in printed
    assert not (tmp_path / "site").exists()


def test_what_is_left_out_is_said(changed, tmp_path, monkeypatch):
    there = changed / f"rulings/{FIRST}.claude-opus-5-6.json"
    (changed / "rulings/again.json").write_bytes(there.read_bytes() + b"\n")
    code, printed = run(changed, monkeypatch, tmp_path / "site")
    assert code == 0
    assert "Left out: rulings/again.json: it is not in the Book yet." in flat(printed)


def test_a_folder_that_is_a_file_is_said_plainly(repository, tmp_path, monkeypatch):
    (tmp_path / "site").write_text("a file")
    code, printed = run(repository, monkeypatch, tmp_path / "site", "--over")
    assert code == 1
    assert "could not be written" in flat(printed)


# --- The page's own words -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def page(made):
    return made.files["index.html"].decode("utf-8")


def plain(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_every_number_on_the_page_is_counted(page, made, repository):
    assert "$" not in page
    words = plain(page)
    back = precedent.returns([case for _, case in precedent.load(repository / "book")])
    for handed, arm in ((False, "when not shown the past ruling"), (True, "when shown it")):
        settled = [row for row in back if row["handed"] is handed and row["same_way"] is not None]
        same = sum(row["same_way"] for row in settled)
        assert f"{same} of {len(settled)} {arm}" in words
    assert made.exact == made.pointers
    assert f"That is so for all {made.pointers} pointers in the {made.debates} debates." in words


def test_the_page_says_who_made_the_pointers(page, records):
    """On the road through my own machine the API makes every pointer, so "exact" says nothing of
    the speaker there. Only the hosted speakers had to write theirs."""
    counts = Counter()
    for record in records.values():
        hosted = record["producer"]["runner"] == "hosted"
        counts["debates", hosted] += 1
        counts["pointers", hosted] += sum(count_checks(record).values())
    words = plain(page)
    assert f"In {counts['debates', False]} of the debates the Claude API made them" in words
    assert (
        f"In the other {counts['debates', True]} the speakers had to write their own, "
        f"{counts['pointers', True]} in all" in words
    )


def test_what_the_page_says_of_the_clerks_exams_is_what_the_files_say(page):
    """It did not pass the first and passed the second, and both had twelve claims."""
    passed = []
    for name in ("clerk-exam", "clerk-exam-2"):
        code, printed = cbc("exam", ROOT / f"findings/{name}.claude-haiku-5-5.json")
        kinds = re.findall(r"(\w+) claims marked right: \d of (\d)\.", printed)
        assert kinds == [("True", "5"), ("False", "5"), ("Open", "2")]
        passed.append(code == 0 and "The clerk PASSED its exam." in printed)
    assert passed == [False, True]
    words = plain(page)
    assert "twelve claims" in words and "five true, five false and two" in words
    assert "The clerk did not pass" in words
    assert "the clerk passed that one" in words


def test_a_ruling_is_compared_with_the_one_that_stood_and_the_page_says_so(page, repository):
    """By the second round the house had changed its side on two questions. A visitor who counts
    against the first debate of each row gets another number, so the page has to say why."""
    cases = [case for _, case in precedent.load(repository / "book")]
    newer = {
        precedent.entry_of(precedent.case_named(cases, row["past"]))["question"]
        for row in precedent.returns(cases)
        if precedent.entry_of(precedent.case_named(cases, row["past"]))["question"] != row["past"]
    }
    assert len(newer) == 2
    words = plain(page)
    assert "took the same side as the past ruling that stood at the time" in words
    assert "On two questions that was no longer the first one" in words
    assert "same side as the first" not in words


def test_what_i_say_about_the_counts_was_written_for_these_counts(repository):
    """The page says there is no difference anyone could see. Should the counts change, that
    sentence has to be read again, and then this test changed with it."""
    back = precedent.returns([case for _, case in precedent.load(repository / "book")])
    seen = Counter((row["handed"], row["same_way"]) for row in back)
    assert seen == {
        (False, True): 4,
        (False, False): 4,
        (False, None): 2,
        (True, True): 5,
        (True, False): 4,
        (True, None): 1,
    }


def test_the_opening_shows_a_real_quote(page, debates):
    said = debates[FIRST]["speeches"][4]
    [place] = said["quotes"][3]
    spoken = "".join(text for text, _, _ in said["pieces"])
    opening = re.search(r'<p id="said">(.*?)</p>', page, re.S)[1]
    assert squeezed(re.sub(r"<[^>]+>", "", opening)) in squeezed(spoken)
    sentence = paper_on_the_page(debates[FIRST], place["paper"])[place["first"]]
    assert squeezed(sentence) in squeezed(plain(page))
    assert place["first"] + 1 == 19 and "19th sentence of his opening" in plain(page)


def test_every_debate_is_linked_from_the_page_itself(page, debates):
    assert set(re.findall(r'<a class="cell[^"]*" href="#([^"]+)"', page)) == set(debates)


def test_each_question_is_told_with_its_debates_in_order(page):
    rows = re.findall(r'<div class="question">(.*?)</div>\s*</div>', page, re.S)
    assert len(rows) == 7
    first = plain(rows[0])
    assert first.startswith("This house believes a good question teaches more than a good answer.")
    labels = re.findall(r"<span>(.*?)</span>", rows[0])
    assert labels == [
        "First debate, Claude Haiku 5.5",
        "First debate, Claude Fable 5.2",
        "In other words, not shown the past ruling",
        "In other words, shown the past ruling",
        "As a denial, not shown the past ruling",
        "As a denial, shown the past ruling",
        "A test of the pointers",
    ]
    assert "A trial run of the pointer test" in rows[6]


# --- The page's own files -----------------------------------------------------------------------

PAGE = gallery.PAGE
OWN = sorted(path for path in PAGE.rglob("*") if path.is_file())
TEXTS = [path for path in OWN if path.suffix in (".html", ".css", ".js", ".svg")]


def source(name):
    return (PAGE / name).read_text(encoding="utf-8")


def asked_for():
    """Every file the page's own files ask for, as they name it."""
    found = set(re.findall(r'(?:src|srcset)="([^"]+)"', source("index.html")))
    found |= set(re.findall(r'<link[^>]+href="([^"$]+)"', source("index.html")))
    found |= set(re.findall(r"url\(([^)]+)\)", source("style.css")))
    for path in PAGE.glob("*.js"):
        found |= {
            name.removeprefix("./") for name in re.findall(r'from "([^"]+)"', source(path.name))
        }
    return {name.strip("\"'") for name in found}


def test_the_browser_is_told_to_ask_no_other_site_for_anything():
    [rules] = re.findall(r'Content-Security-Policy" content="([^"]+)"', source("index.html"))
    asked = {rule.split()[0]: rule.split()[1:] for rule in rules.split("; ")}
    assert asked["default-src"] == ["'none'"]
    assert {where for places in asked.values() for where in places} == {"'none'", "'self'"}


def test_nothing_the_page_loads_is_on_another_site():
    assert asked_for()
    assert [name for name in asked_for() if "//" in name or name.startswith("data:")] == []
    for path in PAGE.glob("*.js"):
        # The page fetches its debates from its own folder and nothing else.
        assert re.findall(r"fetch\(([^)]*)\)", source(path.name)) in ([], ["`d/${id}.json`"])
        assert "http" not in source(path.name).replace("http://www.w3.org/2000/svg", "")


def test_each_file_the_page_asks_for_is_there_and_none_is_carried_for_nothing():
    here = {path.relative_to(PAGE).as_posix() for path in OWN}
    asked = asked_for()
    assert asked - here == set()
    kept = {"index.html", "art/share.jpg"} | {name for name in here if name.endswith(".txt")}
    assert here - asked - kept == set()
    assert "art/share.jpg" in source("index.html")


def test_each_font_carries_its_licence():
    licences = " ".join(path.read_text(encoding="utf-8") for path in PAGE.glob("fonts/*.txt"))
    assert "The Sofia Sans Project Authors" in licences
    assert "The Source Serif 4 Project Authors" in licences
    assert licences.count("SIL OPEN FONT LICENSE Version 1.1") == 2


def size_of(webp):
    """The width and height written in a lossy WebP file."""
    assert webp[:4] == b"RIFF" and webp[8:16] == b"WEBPVP8 "
    return tuple(int.from_bytes(webp[at : at + 2], "little") & 0x3FFF for at in (26, 28))


def test_every_painting_comes_by_day_and_by_night_and_is_told_in_words():
    paintings = re.findall(
        r'<picture><source srcset="art/([a-z]+)-night.webp" [^>]*data-night>'
        r'<img src="art/([a-z]+)-day.webp" width="(\d+)" height="(\d+)" alt="([^"]+)"',
        source("index.html"),
    )
    assert [day for _, day, *_ in paintings] == [
        "opening",
        "chamber",
        "judge",
        "clerk",
        "records",
        "ending",
    ]
    for night, day, width, height, told in paintings:
        assert night == day
        assert len(told) > 60
        for light in ("day", "night"):
            held = (PAGE / f"art/{day}-{light}.webp").read_bytes()
            assert size_of(held) == (int(width), int(height))
            assert len(held) < 200_000


@pytest.mark.parametrize("path", TEXTS, ids=lambda path: path.name)
def test_the_pages_own_words_claim_no_more_than_a_pin_can_show(path):
    assert CLAIMS_TOO_MUCH.findall(path.read_text(encoding="utf-8")) == []


def test_the_page_says_who_made_it(page):
    assert "Made by Francis Obidike" in plain(page)


def test_no_debate_file_is_bigger_than_a_phone_should_wait_for(made):
    assert max(len(held) for name, held in made.files.items() if name.startswith("d/")) < 120_000


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None and "CI" not in os.environ, reason="node is not installed here")
def test_the_visitors_check_follows_the_programs_rule():
    """Every letter counts and white space does not, as `record.make_pin` looks for words."""
    held = "A question may open the door, but answers built the house."
    said = [
        held,
        "  A question may open\nthe door, but answers  built the house. ",
        "A question may open the door, but answers burned the house.",
        "A question may open the door, but answers built the house",
        "a question may open the door, but answers built the house.",
        "A question may open the door, but answers never built the house.",
        "",
    ]
    script = (
        f"import {{ difference, exact }} from {json.dumps((PAGE / 'check.js').as_uri())};"
        f"const held = {json.dumps(held)};"
        f"console.log(JSON.stringify({json.dumps(said)}.map("
        "(said) => [exact(said, held), difference(said, held)])));"
    )
    ran = subprocess.run(
        [NODE, "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    found = json.loads(ran.stdout)
    assert [same for same, _ in found] == [squeezed(one) == squeezed(held) for one in said]
    assert [same for same, _ in found] == [True, True, False, False, False, False, False]
    for one, (_, parts) in zip(said, found, strict=True):
        assert [word for kind, word in parts if kind != "missing"] == one.split()
        assert [word for kind, word in parts if kind != "added"] == held.split()
    assert [part for part in found[2][1] if part[0] != "same"] == [
        ["added", "burned"],
        ["missing", "built"],
    ]


@pytest.mark.skipif(NODE is None and "CI" not in os.environ, reason="node is not installed here")
def test_the_light_falls_where_each_speaker_is_painted():
    """In both paintings Broad stands on the left, Cicero in the middle and Omnibus on the right,
    each about as far from the next as the lecterns are."""
    script = (
        f"import {{ HALL, STAGE }} from {json.dumps((PAGE / 'chamber.js').as_uri())};"
        "console.log(JSON.stringify([HALL, STAGE]));"
    )
    ran = subprocess.run(
        [NODE, "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    html = source("index.html")
    for place, painting in zip(json.loads(ran.stdout), ("opening", "chamber"), strict=True):
        wide, high = place["size"]
        assert f'art/{painting}-day.webp" width="{wide}" height="{high}"' in html
        for spots in (place["heads"], place["figures"]):
            broad, cicero, omnibus = (spots[name][0] for name in ("Broad", "Cicero", "Omnibus"))
            assert 0 < broad < cicero < omnibus < wide
            assert abs((cicero - broad) - (omnibus - cicero)) < wide / 20
        for name, (x, y) in place["heads"].items():
            figure = place["figures"][name]
            assert abs(x - figure[0]) < wide / 30 and 0 < y < figure[1] < high


def test_the_page_ships_inside_the_wheel(tmp_path):
    wheel = next(WheelBuilder(str(ROOT)).build(directory=str(tmp_path), versions=["standard"]))
    with zipfile.ZipFile(wheel) as built:
        for path in OWN:
            assert built.read(f"cbc/page/{path.relative_to(PAGE).as_posix()}") == path.read_bytes()


# --- The README and the publishing ---


def test_the_readme_tells_of_the_gallery_as_it_is(made):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    words = " ".join(readme.split())
    assert readme.count(f"]({gallery.ADDRESS})") >= 1
    assert f"all {made.debates} recorded debates" in words
    assert f"any of its {made.pointers} pointers" in words
    for path in re.findall(r'(?:src|srcset)="(src/cbc/page/[^"]+)"', readme):
        assert (ROOT / path).is_file(), path


def jobs():
    """Each job of the CI file, by name, as its lines."""
    lines = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8").splitlines()
    found, name = {}, None
    for line in lines[lines.index("jobs:") + 1 :]:
        if head := re.fullmatch(r"  (\w+):", line):
            name = head[1]
            found[name] = []
        elif name and line.strip() and not line.strip().startswith("#"):
            found[name].append(line.strip())
    return found


def test_the_site_is_published_from_main_and_only_after_the_tests_pass():
    found = jobs()
    assert set(found) == {"test", "pages"}
    assert "needs: test" in found["pages"]
    assert "if: github.event_name == 'push'" in found["pages"]
    top = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "  push:\n    branches: [main]\n" in top.split("jobs:")[0]
    made_by = [line for line in found["pages"] if "cbc gallery" in line]
    put_up = [line.removeprefix("path: ") for line in found["pages"] if line.startswith("path:")]
    assert made_by == [f"- run: uv run cbc gallery {put_up[0]}"] and len(put_up) == 1


def test_only_the_publishing_job_may_write():
    may = [(job, line) for job, lines in jobs().items() for line in lines if "write" in line]
    assert may == [("pages", "pages: write"), ("pages", "id-token: write")]
    top = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "write" not in top.split("jobs:")[0]
