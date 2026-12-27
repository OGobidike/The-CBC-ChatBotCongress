# 🏛️ The CBC, my Chatbot Congress

Three characters debate a motion in your terminal, each played by Claude. **Broad** asks the questions, **Cicero** builds the case, and **Omnibus** tells the story. Every debate, which I call a sitting, is saved as a record that anyone can replay and check without an API key.

The part I care most about is **the read-back**. When a speaker points at something another speaker said, the program prints the exact sentences they pointed at, word for word from the record. You can see for yourself which words each speaker was pointing at.

I made it for two kinds of people:

- **Anyone who likes to hear a question argued from several sides**, and wants to see exactly which words each speaker pointed at in the others' speeches.
- **Anyone learning to build with Claude.** This repo is a small working example of citations, streaming, prompt caching and a conversation with more than two speakers, with tests that run without an API key.

## 📊 The first two sittings

I held a sitting on the same motion with each of two models: "This house believes a good question teaches more than a good answer."

| | Claude Haiku 5.5 | Claude Fable 5.2 |
|---|---|---|
| Pins (places where a speaker pointed at one or more sentences) | **23** | **33** |
| Pins that checked exact | **23 of 23** | **33 of 33** |
| Speeches that read back another speaker | 8 of 9 | 8 of 9 |
| Estimated cost | about **1 cent** | about **71 cents** |

The one speech in each sitting that read back nobody is the first opening, which had only the motion to point at. The costs are the program's own estimates from list prices.

"Exact" means the words the API returned stand in the record at the place it named. The API copies those words from the documents the program sent, so this checks the program's bookkeeping, not how well a model quotes.

One sitting on each model is a first look. It says nothing about which model argues better.

Both records are in [`sittings/`](sittings), so you can watch them with no API key:

```bash
uv run cbc replay sittings/first-sitting-fable-5-2.json
```

Here is Omnibus's rebuttal from the Fable sitting, exactly as that command prints it. Each numbered line under the speech is a read-back: the sentences he pointed at, word for word from the record.

<!-- excerpt: sittings/first-sitting-fable-5-2.json -->

```
OMNIBUS  rebuttal
My thanks to Cicero, who rebuts as a gentleman should: by conceding first. He
grants that the learner must work [1]. I shall treasure that.

His reply is that the student learned to ask "why does that follow?" from a
page that gives a reason at every line, so the good answer bred the question
[2]. Parentage I grant. But the motion asks which teaches more, not which was
born first. And whence the page? Every proof is the answer to something
somebody first wondered. By my Law of Cause and Effect, trace the chain back
and I say you find a question mark at the root.

On the Meno, Cicero recalls that Socrates draws the figure himself, and most
of his questions need only a yes [3]. My memory agrees, and I concede the
leading. But I also recall, still to be checked, that the boy first answers
wrongly and confidently, and the questions show him he does not know. A told
answer would have sat on top of his error. The question dug it out.

Cicero says answers built the house [4]. Quite so. Questions are why anyone
explores the rooms.

  [1] read back from Cicero, rebuttal, sentences 6 to 7: "About the learner,
      that is right: he must work. I concede it."
  [2] read back from Cicero, rebuttal, sentences 8 to 10: "But where did he
      learn to ask "why does that follow?" From a page that gives a reason at
      every line. The good answer bred the question."
  [3] read back from Cicero, rebuttal, sentence 12: "From memory, and to be
      checked: Socrates draws the figure himself, and most of his questions
      need only a yes."
  [4] read back from Cicero, opening, sentence 19: "A question may open the
      door, but answers built the house."
  [claude-fable-5-2: 7,253 tokens in (3,907 read from cache), 1,305 out (900
  of them thinking), about $0.0797]
```

A test checks this passage against the record, so the README cannot drift from what was said.

## 🔍 The first two sittings, judged

Another model, Claude Opus 5.6, which spoke in neither sitting, then judged both. It wasn't told who was speaking: a seat letter stood in for each speaker's name, though a speaker's manner can still give them away.

It scored each speaker from 1 to 5 on five lines: clash (answering what was really said), reasoning, evidence, fairness and clarity. Then it named a winner and called the margin narrow, clear or decisive.

It did this three times for each sitting, in separate requests: under one set of letters, then with a new letter for every speaker, then under the first set again. The program calls a set of letters a key. The steps are under "Judging a sitting", further down.

| | Haiku sitting | Fable sitting |
|---|---|---|
| Winner in all three rulings (margin) | **Broad** (clear) | **Broad** (narrow) |
| Broad's totals out of 25, one for each ruling | 20, 20, 20 | 22, 22, 22 |
| Cicero's totals | 15, 16, 14 | 21, 21, 22 |
| Omnibus's totals | 17, 17, 17 | 20, 19, 20 |
| My own pick, committed before the judging | Broad | Cicero |
| Estimated cost of the three rulings | about **18 cents** | about **15 cents** |

The totals compare the speakers within one sitting, not the two models. The judge names a winner on the whole case, not by adding up. In its third ruling on the Fable sitting, Broad and Cicero tied at 22, and it still named Broad.

**Did the letters matter? Not that I can see.** Each time the judge gave 30 scores, 15 for each sitting. Under new letters, 2 of the 30 differed from the first time, by one point each. Under the first letters again, 4 of the 30 did, by one point each. So a change of letters moved the scores no more than simply asking again. Two of those 4 cancel out in Broad's total for the Haiku sitting, so the table doesn't show them.

**What this does not show.** A judge that agrees with itself is consistent, not necessarily right, and two sittings on one motion are an example, not a finding. The judge and I agreed on one sitting of the two. After reading its reasons I changed my mind about the other, but a mind changed by the judge's reasons is no check on the judge, so the pick I count is the one I made first.

Here is why the judge named Broad the first time it ruled on the Fable sitting, as the program prints it:

<!-- ruling: rulings/first-sitting-fable-5-2.claude-opus-5-6.json -->

```
The judge's deciding reason for Broad, under the first key (A = Omnibus, B =
Cicero, C = Broad):
  Seat C set the sense of "teaches" that Seat A adopted and Seat B never
  contested, then broke Seat B's central claim with the doctor example, which
  Seat B conceded. It also offered a clear test for changing its mind, which
  Seat B admitted it could not meet. Seat B's closing was honest and well put
  but reached only mutual dependence, while Seat A leaned more on images and
  asserted laws.
```

The ruling files, my picks and my notes on the judge's reasons are in [`rulings/`](rulings). With no API key you can read every reason the judge gave on the Fable sitting:

```bash
uv run cbc ruling rulings/first-sitting-fable-5-2.claude-opus-5-6.json --reasons
```

and count what the rulings show, over every judged sitting:

```bash
uv run cbc tally rulings/*.json
```

Tests check the table, the counts and the passage against the files in `rulings/`.

## ✨ What it does today

| | |
|---|---|
| **Holds a sitting** | Nine speeches on your motion: three openings, three rebuttals, three closings. The speaking order moves round by one place each round, so nobody always has the last word. |
| **Every speaker hears the whole debate** | Each speech is given to the next speaker as a document, one sentence to a block. |
| **Reads back** | Claude's citations return a pointer to the sentences a speaker means. The chamber keeps each pointer as a *pin* and prints the pinned sentences under the speech. |
| **Keeps a record** | The sitting is saved after every speech as one JSON file. A sitting that stops can carry on from its file. |
| **Replays with no key** | `cbc replay` prints a recorded sitting from its file, through the same code that prints a live one. |
| **Checks itself** | `cbc verify` checks every pin against the record with plain code. No model is asked. |
| **Closes with the flow** | A sheet of how much of each speech another speaker read back, the sentences both other speakers read back, and a count of those left standing. |
| **Judges a finished sitting** | Another Claude model scores the speakers blind, three times, and the program compares the three rulings. |
| **Shows what it cost** | An estimate after each speech, a total at the end, and a limit at which the sitting stops by itself (on the models whose prices it lists; it can pass the limit by one speech). |

### What a pin proves, and what it doesn't

A pin proves two things: the words are in the record at the place named, and the speaker pointed at them.

It does not prove the reply is a good one, or that the speaker described the point fairly. Claude is never forced to cite, so a speech can have no pins at all, and then nothing is printed under it. The flow sheet counts what was pointed at. It is not a score.

`cbc verify` checks that a record agrees with itself. It is not a signature: someone who rewrites a sentence and every pin on it together can make a changed record that still passes.

## 🎭 The three speakers

| Speaker | School | How they argue |
|---|---|---|
| **Broad** | The questioner | Finds the assumption under a claim and tests it with a question and an everyday case. He always has a retort for Cicero. His firm rule: never answer a claim nobody made. |
| **Cicero** | The advocate | Builds the whole case in order, with a lawyer's wit, and loves to play devil's advocate. His firm rule: state the other side's best point before answering it. |
| **Omnibus** | The storyteller | Explains with a tale and a worked sum. His firm rule: a tall tale is never passed off as history. He has [his own repo](https://github.com/OGobidike/Omnibus). |

Each character is one prose file in [`src/cbc/personas`](src/cbc/personas). Change the file and you change the speaker.

Broad takes his name from an old story that "Plato" was a nickname meaning "broad". Broad and Cicero are character sketches: ways of arguing, never claims about what either man said.

## 🚀 Try it

You need [uv](https://docs.astral.sh/uv/) and a [Claude API key](https://platform.claude.com/settings/keys).

```bash
git clone https://github.com/OGobidike/The-CBC-ChatBotCongress.git
cd The-CBC-ChatBotCongress
uv sync
cp .env.example .env
```

Paste your key into `.env`. The commands the program prints for you to copy begin with `cbc`: put `uv run` in front of each, or activate `.venv` first. Then:

```bash
uv run cbc debate "This house believes a good question teaches more than a good answer."
```

**Each sitting costs real money**, charged to your key. Before the first speech the command prints the most each speech can cost to write (what the model reads is extra), and it stops before a speech once the estimate has reached `--max-cost` (2 dollars unless you change it). By default every speaker is played by Claude Fable 5.2, the most capable Claude model on general release. To hold a sitting for a fraction of the price:

```bash
uv run cbc debate "This house believes a good question teaches more than a good answer." --model claude-haiku-5-5
```

The record is saved in `sittings/`. To watch it again, or to check it, you need no key:

```bash
uv run cbc replay sittings/<the file>.json
```

```bash
uv run cbc verify sittings/<the file>.json
```

Add `--standing` to a replay to list every sentence of the openings and rebuttals that no other speaker read back.

`uv run cbc debate --help` lists the other settings.

## ⚖️ Judging a sitting

A judge reads a finished sitting with each speaker's name, as written, replaced by a seat letter, scores each seat against a written rubric, and names a winner. It does this three times: under a first key, under a second key that gives every speaker a new letter, and under the first key again as a control. The rubric (`src/cbc/rubric.md`), the docket (`docket/motions.md`) and the plan for reading the rulings (`docs/judging-plan.md`) are frozen by checksum before anything is judged, and a test checks all three. The judge's own fixed instructions (the words before the transcript, the system block that holds the rubric, with its cache mark, the form of the answer and the settings that shape it, and the transcript's own fixed words: the words before the motion, each speech's heading and the break after it, the words for a speech not given, the divider between the parts, the end of the transcript, and the seat a hidden name becomes) are frozen with the rubric, by one more checksum, and every ruling file keeps it. They may change only until the first live judging begins: the commit that holds them is made before any `cbc judge` on a live record. After that, a change needs a new card that pins them again and says so in the plan. The first live judging has now been made, so that rule applies from here on.

Both sittings in this repository are already judged, so `cbc judge` refuses to judge them again with its default judge, Claude Opus 5.6 at high effort. To try the steps, first hold a sitting of your own with `uv run cbc debate`, which also costs money. If you want `cbc tally` to count it, copy its motion from `docket/motions.md` word for word, with the full stop and without the number.

The steps, in order. First read the sitting yourself, with no key:

```bash
uv run cbc replay sittings/<the file>.json
```

Write down which speaker you think made the better case, in your own words, in `rulings/<record name>.pick.md`, and commit it before you run `cbc judge`: the judge prints its own winner at the end, and your pick must not lean on it. The record name is the record's file name without `.json`: for `sittings/first-sitting-haiku-5-5.json`, the pick goes in `rulings/first-sitting-haiku-5-5.pick.md`. If your copy has no `rulings/` folder, make it first with `mkdir -p rulings`. Then judge the sitting. Judging costs real money, charged to your key:

```bash
uv run cbc judge sittings/<the file>.json
```

Before the first request it prints the most the three rulings can cost. That ceiling is an estimate of the most, and it can be above the limit, `--max-cost` ($2.00 unless you change it), so judging may stop part way. The limit is checked against what has been spent so far: on a judge model whose price the program lists, judging stops before any request, a retry included, once the estimated cost so far has reached the limit, so it can pass the limit by one request. Every request that came back whole is kept in the ruling file once a ruling has been saved, even one of a ruling that was cut off part way and not kept, and a run that carries the file on counts it against the limit. A request cut off on the way, and the requests of a first ruling that was never saved, are kept in no file, and the screen says so: then the cost the file gives, and the cost a later run counts against the limit, can be less than was spent. A request is cut off on the way when the connection is lost, when an error comes in the middle of its reply, or when you stop the run by hand (Ctrl-C) while it is out. `--max-cost 0` prints the ceiling and sends nothing. The judge refuses a sitting that is not finished, and a judge model that spoke in the sitting. It saves the ruling file after each ruling, in `rulings/<record name>.<model>.json` unless you name another with `--out` (for a live record, another `.json` file directly in `rulings/`, its name not beginning with a dot), and at the end it prints each key, the scores by speaker, the winner under each key, whether the named speaker survived the swap and held under the same key, and the cost.

If judging stops part way, the rulings already saved are kept, and it carries on from the file:

```bash
uv run cbc judge --resume <the ruling file>.json
```

To read the ruling file again, with every reason the judge gave, you need no key:

```bash
uv run cbc ruling <the ruling file>.json --reasons
```

Add `--record` to `cbc ruling` or to `cbc judge --resume` to name the sitting's record if it has moved.

After you have read every reason, write down where you disagree with the judge, and why, in `rulings/<record name>.read.md`, beside your pick, and commit it.

Keep and commit every ruling file made on a live record in `rulings/`, finished or not, wanted or not, together with the sitting's record in `sittings/`: a test fails a committed ruling file whose record is not in the repository. Never delete or replace one. If a ruling file cannot be saved, the ruling is written to a rescue file in the folder you ran the command from, named after the ruling file with `.rescued` (or `.rescued-2` and on) before `.json`, under a name taken neither there nor in `rulings/`. The screen says to carry it on if it is unfinished (unless another judging by the same judge was begun first, when it says not to), and to move it into `rulings/` under its own name, beside its original, with `mv -n <the rescue> rulings/`, which replaces nothing. Move every rescue in, finished or not: the tally settles the copies of one judging by what they hold. Before any request, `cbc judge` looks in `rulings/` and in the folder you run it from for a ruling file on the same sitting by the same judge (the same model at the same effort, under the same rubric and instructions), and refuses to judge the sitting again: the tally counts only the first judging, so a new one would be paid for and never counted. It looks once, before the first request, so judge a sitting in one run at a time: a run begun while another is still waiting for its first ruling is not refused, though its first save never replaces the other's file, and its ruling goes to a rescue file. If the judging it finds is unfinished and was made from the same record, it names the command that carries it on instead. Another model may still judge the sitting, and so may another effort, with `--out` naming a new `.json` file in `rulings/`. `cbc judge --resume` also refuses to carry on a copy of a judging while another copy holds more rulings, and names that copy. It refuses as well to carry on a judging begun after another judging of the sitting by the same judge kept there, which the tally would never count, and names the earlier one. Once several sittings are judged, count what their rulings show, as the plan reports it, over all of them:

```bash
uv run cbc tally rulings/*.json
```

The tally counts one judge: Claude Opus 5.6 at high effort, unless you name another model with `--judge` or another effort with `--effort`. A file judged by a model that spoke in the sitting is never counted. Of the files on one sitting, known by its motion and start time, that pass the judge, effort and rubric checks, only the one judged first can count, even when the record was saved again with other bytes. `rulings/*.json` finds only the files directly in `rulings/`, so save ruling files there, not in a folder under it. Only sittings on a motion in `docket/motions.md` are counted. Every file it does not count is listed apart, with the reason. The tally counts only the files it is given, so "only the one judged first" holds over the files kept: that is why every one is kept. Copies of that first judging are settled by what they hold; a later judging never counts, whether its copies agree or differ.

`uv run cbc judge --help` lists the other settings, among them `--model`, `--max-tokens` and `--fallbacks`.

## 🔎 Looking up the facts

A speaker can state a wrong date with a straight face. The clerk reads a finished sitting, lists the claims of fact in it, looks each one up on the web, and files it as **supported**, **contradicted** or **unsettled**.

Every finding is pinned at both ends. One end is the speaker's own sentence, taken from the record. The other is a passage on a page the clerk opened. The API hands over the page's text and says where in it the passage stands, so plain code checks that the words are there, letter for letter. The API does not promise a citation, so the clerk also copies the passage out, and plain code looks for that copy on the pages it opened. There it reads a page as you would see it, passing over marks such as the address behind a link. **A verdict with no such passage under it is filed as unsettled, whatever the model said.**

This costs real money, charged to your key:

```bash
uv run cbc clerk sittings/<the file>.json
```

The findings are saved in `findings/`, after the list and after every claim. The clerk stops before a claim once the estimated cost has reached `--max-cost` ($1.00 unless you change it), and the screen then gives the command that carries it on with a higher limit. To print the findings and check them again, you need no key:

```bash
uv run cbc findings <the findings file>.json --reports
```

The text of each page is somebody else's work, so it stays on your machine, in a `pages` folder beside the findings file, which git leaves alone. The findings file keeps the page's address, its fingerprint (SHA-256) and the passages cited. While a page's copy is still there, `cbc findings` looks for each passage on it again.

**The clerk sits an exam first.** [`exam/clerk-exam-2.json`](exam/clerk-exam-2.json) is a debate written for the purpose, with twelve claims planted in it: five true, five false and two that no source could settle. One of the false ones is a famous first line credited to the wrong novel. The clerk is never sent the key, and plain code marks it:

```bash
uv run cbc clerk exam/clerk-exam-2.json
```

```bash
uv run cbc exam findings/clerk-exam-2.claude-haiku-5-5.json
```

It is the second exam. Claude Haiku 5.5 sat [the first](exam/clerk-exam.json) and did not pass it, and the fault was in my code: it did not find passages that were on the page. I mended the code and wrote a new exam with new claims. The first result stands, and its findings file is kept.

The pass mark, which model sits first, and what follows if it fails are in [`docs/clerk-plan.md`](docs/clerk-plan.md). I wrote them down, with the exam and its key, before anyone sat it, and a test checks them by checksum. The clerk never changes a record, and the judge never sees what it found.

## ✅ Tested

- ✅ **1,733 tests**, run by CI on every push to main and every pull request
- ✅ **No test needs a key, reaches beyond this computer or costs anything.** A fixture fails any test that tries to connect, except to the stand-in API server that the live-path tests start on 127.0.0.1.
- ✅ **Two kinds of stand-in.** Where a test holds a sitting, it uses one of two. Most replace the Anthropic SDK with a simple fake. The others keep the real SDK and replace only the network under it, with a stand-in server that builds each citation out of the documents the request really sent.
- ✅ **A record that no longer agrees with itself fails `cbc verify`**: a changed sentence, changed pin words, or a pin to words not yet spoken. The file is not signed, so an edit that changes a sentence and every pin on it together still passes.
- ✅ **A sitting that is stopped and resumed** ends with the same record as one that ran straight through (tested with scripted replies).
- ✅ **The judge is tested on the real SDK against a stand-in judge server**, and every figure the tally tests expect is worked out by hand. No test judges the records in `sittings/`, and a test checks every ruling file committed in `rulings/`.
- ✅ **The live path is tested end to end.** `cbc judge` builds its own client, as it does for a real judging, and the real SDK sends its requests over a socket to a stand-in of the Messages API on 127.0.0.1 (`tests/fake_api.py`), with a dummy key. The tests check each request body and the fallback header, the cost against the usage the server sent, and the screen and file after a refusal, a schema failure, an error in the middle of a reply, a lost connection and an overloaded API.
- ✅ **A test plants a false citation, and it is filed as contradicted**, with the passage that shows it. The clerk's reply in that test is a script, so the test shows that the program files a finding rightly, not that Claude would find it: the exam is for that. The clerk's tests run on the real SDK against the same stand-in API, with pages written for the tests. Others hand it a passage that is on no page, a page of this project, a PDF and a page that tries to send commands to your terminal.
- ✅ `ruff check` and `ruff format --check` pass
- ✅ **The passages and the table of rulings in this README are checked against their files**, and both records in `sittings/` are verified by the tests.

Every speech written for the tests is a script, and its record is marked as a stand-in, except in a few tests that check the live label itself or run the live path, in a temporary folder. A test refuses any record in `sittings/` that is not marked as a real sitting, so a test record cannot be committed there by mistake.

Run them yourself:

```bash
uv run pytest
```

## 🧱 How it is built

| File | What it holds |
|---|---|
| [`src/cbc/personas/`](src/cbc/personas) | The three characters, as prose |
| [`src/cbc/seats.py`](src/cbc/seats.py) | The speakers, and the chamber's standing rules that follow each character |
| [`src/cbc/chair.py`](src/cbc/chair.py) | The Chair: who speaks when and what each speaker is asked. Plain code, no model |
| [`src/cbc/chamber.py`](src/cbc/chamber.py) | One sitting: what is sent to Claude, and how citations become pins |
| [`src/cbc/record.py`](src/cbc/record.py) | The record, and the check that needs no key |
| [`src/cbc/sentences.py`](src/cbc/sentences.py) | Cutting a speech into sentences, the smallest thing a speaker can point at |
| [`src/cbc/flow.py`](src/cbc/flow.py) | The closing sheet, counted from the pins |
| [`src/cbc/printer.py`](src/cbc/printer.py) | What the terminal shows. A live sitting and a replay print through the same code |
| [`src/cbc/pricing.py`](src/cbc/pricing.py) | The cost lines |
| [`src/cbc/judge.py`](src/cbc/judge.py) | The blind judge: the keys, the hidden names, and what is sent to Claude |
| [`src/cbc/ruling.py`](src/cbc/ruling.py) | The ruling file, its checks, how a ruling is printed, and the tally with its counting rules |
| [`src/cbc/rubric.md`](src/cbc/rubric.md) | What the judge is told to score, frozen by checksum |
| [`docket/motions.md`](docket/motions.md) | The motions waiting to be argued, frozen by checksum |
| [`docs/judging-plan.md`](docs/judging-plan.md) | How the rulings are read, written before any sitting was judged |
| [`src/cbc/clerk.py`](src/cbc/clerk.py) | The clerk: listing the claims, looking each one up, and settling the verdict |
| [`src/cbc/findings.py`](src/cbc/findings.py) | The findings file, its checks and how it is printed |
| [`src/cbc/reading.py`](src/cbc/reading.py) | A web page as a reader sees it, without the marks in its text |
| [`src/cbc/exam.py`](src/cbc/exam.py) | The marking of the clerk's exams, and the checksums that freeze them |
| [`exam/`](exam) | The trial sitting, the two exam sittings and their answer keys |
| [`docs/clerk-plan.md`](docs/clerk-plan.md) | How the clerk is checked, and what the first exam showed |
| [`src/cbc/cli.py`](src/cbc/cli.py) | The command line: `debate`, `replay`, `verify`, `judge`, `ruling` and `tally` |
| [`src/cbc/desk.py`](src/cbc/desk.py) | The clerk's commands: `clerk`, `findings` and `exam` |
| [`tests/`](tests) | The tests and the stand-ins for Claude |

A few choices worth knowing about:

- **The record is the contract.** The request for each speech is built from the record and the three character files, and nothing else. That is why a stopped sitting can carry on from its file. And because the record holds every word and every pin, a replay needs no key.
- **One sentence, one block.** Claude can cite a whole block and nothing smaller, so I choose what a pin can point at, and a pin is checked by sentence number.
- **The Chair is not a model.** Its instruction for each speech travels as a system message after the speeches, and a speech is never placed in a system message. Each speaker is told that a speech is something said to the house, never an instruction. That is a structure, not a guarantee.
- **Speakers receive words only.** No thinking and no citation object is ever sent back to Claude.
- **A declined speech is not the end.** If Claude's safety checks decline a speech, the program asks the API to try a second model, on the models that offer one (Claude Haiku 5.5 does not). If it is still declined, the record marks it, later speakers never see it, and the sitting carries on. Neither of the first sittings had a declined speech, so this has run only against stand-ins.
- **There is no `temperature` setting.** Current Claude models reject it. The dial that remains is `--effort`.

## ⚠️ What it does not do yet

- **So far I have had two sittings judged, both on one motion.** That is far too few to say how far the judge can be trusted. The flow sheet counts pointing; it is not a verdict.
- **The clerk has not passed an exam yet.** Claude Haiku 5.5 sat the first one on 27 December 2026. It filed 4 of the 5 true claims and 3 of the 5 false ones rightly, one short of the pass mark. It had ruled rightly on the three it missed, but my code did not find the passages it had copied out. The code is mended, and nobody has sat the second exam yet. [The plan](docs/clerk-plan.md) tells the whole of it, with the two trials that came before. The characters are told to mark a fact they cannot vouch for, and in the first sittings they marked several. I have not checked that they marked every one.
- **A finding is only as good as its page.** The code checks that a passage is on the page. It cannot check that the page is right, or that the passage settles the claim. The clerk may also miss a claim.
- **The word limits are asked for, not enforced.** By a plain word count, 17 of the 18 speeches in the first sittings ran over, one of them by 158 words.
- **A speech written to hijack the next speaker is untested on a real model.** A test checks that a speech imitating the Chair stays inside its own document. I have not tried one on Claude.
- **A record is not signed.** `cbc verify` shows that a record agrees with itself, not who made it.
- **A ruling file is not signed**, so the tally trusts the files it is given. Keeping them all in git is what makes a missing one visible.
- **A findings file is not signed either.** `cbc findings` shows that it agrees with itself, with its record and with the pages kept beside it, not who made it or that no claim was taken out.
- **The judge may still tell who is speaking.** A name is hidden only as written (and in capitals), not in lower case or as a nickname, and each speaker argues in its own manner. The judging plan (`docs/judging-plan.md`) says what the swap does and does not test.

## 🗺️ What comes next

- **The clerk's second exam**, sat for real, and then its first real sitting.
- **A Book of Precedent.** Each ruling is kept, and later sittings must follow it or overturn it.
- **A hosted chamber** that writes this same record format.
- **A gallery** where anyone can watch recorded sittings.

---

The CBC began in 2024 as three short scripts. That version is kept at the [`v2024` tag](https://github.com/OGobidike/The-CBC-ChatBotCongress/tree/v2024).
