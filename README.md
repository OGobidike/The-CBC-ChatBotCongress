# 🏛️ The CBC, my Chatbot Congress

<a href="https://ogobidike.github.io/The-CBC-ChatBotCongress/"><picture><source media="(prefers-color-scheme: dark)" srcset="src/cbc/page/art/chamber-night.webp"><img src="src/cbc/page/art/chamber-day.webp" alt="The debating chamber, seen from the front. Broad, Cicero and Omnibus stand at three lecterns with listeners of every age on both sides, and a city of spires behind the tall windows."></picture></a>

**[Watch the debates in the gallery](https://ogobidike.github.io/The-CBC-ChatBotCongress/).** There is nothing to install, and you need no key.

Three characters debate a motion in your terminal, each played by Claude. **Broad** asks the questions, **Cicero** builds the case, and **Omnibus** tells the story. Every debate, which I call a sitting, is saved as a record that anyone can replay and check without an API key.

The part I care most about is **the read-back**. When a speaker points at something another speaker said, the program prints the exact sentences they pointed at, word for word from the record. You can see for yourself which words each speaker was pointing at.

I made it for two kinds of people:

- **Anyone who likes to hear a question argued from several sides**, and wants to see exactly which words each speaker pointed at in the others' speeches.
- **Anyone learning to build with Claude.** This repo is a small working example of citations, streaming, prompt caching and a conversation with more than two speakers, with tests that run without an API key.

## 🖼️ The gallery

[The gallery](https://ogobidike.github.io/The-CBC-ChatBotCongress/) is one web page with all 35 recorded debates. Touch any of its 924 pointers, which are the words in gold, and it shows you the exact sentence they point at, and who said it. Say who argued best before you open the judge's ruling. Every debate, speech and pointer has its own link, so you can send someone a single one.

`cbc gallery` makes the page from the files in this repo, and every number on it is counted from them. It writes nothing if a record, a ruling, a case or a findings file no longer holds. CI makes it again after each push to main, once the tests have passed. To make it yourself, with no key:

```bash
uv run cbc gallery site
```

```bash
uv run python -m http.server --directory site
```

Then open <http://localhost:8000> in your browser.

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

Five more sittings, on the docket's other five motions, have been judged since. In all seven, the judge named the same speaker all three times. In the twenty debates held after those, it did so in 18.

**What this does not show.** A judge that agrees with itself is consistent, not necessarily right, and the first two sittings, on one motion, are an example, not a finding. The judge and I agreed on one sitting of the two. After reading its reasons I changed my mind about the other, but a mind changed by the judge's reasons is no check on the judge, so the pick I count is the one I made first.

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

and count what the rulings show, over every judged sitting on one of the docket's motions:

```bash
uv run cbc tally rulings/*.json
```

Tests check the table, the counts and the passage against the files in `rulings/`.

## 🗂️ What the clerk found in them

A third job goes to the clerk. It lists the claims of fact in a sitting and looks each one up on the web. Claude Haiku 5.5 did it for both sittings on 27 December 2026, after passing its second exam. It did not pass the first. Both are under "Looking up the facts", further down.

| | Haiku sitting | Fable sitting |
|---|---|---|
| Claims of fact the clerk listed | 2 | 5 |
| Supported | 0 | **4** |
| Contradicted | 0 | **1** |
| Unsettled | **2** | 0 |
| Estimated cost | about **11 cents** | about **68 cents** |

**What it filed as supported.** Three of the four are about the boy in Plato's *Meno*, whom Socrates leads to double a square, and one is about students learning from Euclid. On three of the four its own reports give a doubt:

- **That students learned to prove from Euclid.** No page said it in so many words.
- **That Socrates led the boy by questions.** The page was cut off before the boy's lesson, so the finding rests on its introduction.
- **That most of those questions need only a yes.** This is the clerk's own count.

**What nothing settled.** The clerk found only two claims of fact in the Haiku sitting, and no page it opened settled either one.

**What the speakers wanted checked.** In the two sittings the speakers asked for four of the seven claims to be checked. The clerk filed three of them as supported, all about the *Meno*. No page it opened settled the fourth, Omnibus's Law of Polarity.

**What it filed as contradicted, and why I disagree.** Cicero said that Euclid "asks his reader nothing", and nobody asked for that to be checked. It is the only one of the seven that the clerk filed as contradicted. Here is the finding as the program prints it:

<!-- findings: findings/first-sitting-fable-5-2.claude-haiku-5-5.json -->

```
[1] CONTRADICTED: Euclid's Elements lays out proofs and asks its reader
    nothing.
    Cicero, opening, sentences 7 to 8: "Euclid asks his reader nothing. He
      lays out proofs, and for some two thousand years students who followed
      them learned to prove what he never wrote."
    On the page: Euclid's Elements, Book I, Proposition 1
      http://aleph0.clarku.edu/~djoyce/elements/bookI/propI1.html
      "A few of the propositions, as this one and the next two, solve problems
      by constructions."
    On the page: Euclid's Elements, Book I, Proposition 1
      http://aleph0.clarku.edu/~djoyce/elements/bookI/propI1.html
      "Sometimes the justification is quoted in full as C.N.1 is here, but
      usually it is left to the reader to determine the justification."
    On the page: Constructing an equilateral triangle. Euclid I. 1.
      https://www.themathpage.com/aBookI/propI-1.htm
      "Our first proposition is a problem: On a given straight line AB we will
      be asked to draw an equilateral triangle."
    On the page: Euclid's Elements, Book I, Proposition 1
      http://aleph0.clarku.edu/~djoyce/elements/bookI/propI1.html
      "It is required to construct an equilateral triangle on the straight
      line AB."
```

I had said that I would read every contradicted claim of a real sitting myself, with its page, before I repeated it. I read this one with the four passages the clerk cited, and then opened both pages. I ruled for Cicero:

> He is more tied to the flow of the debate: the others were constructing their proofs in real time, and so was he.

The program found the passages on those pages when the clerk opened them, and Euclid does set his reader tasks. Whether that contradicts a line spoken in a debate is a matter of judgment, and no code can check it. So the clerk's file stays as the clerk made it, and [my ruling](findings/first-sitting-fable-5-2.read.md) stands beside it. I have not checked the other six verdicts by hand.

The costs are the program's own estimates, and these may be too high. Claude Haiku 5.5 costs more when one prompt holds over 100,000 tokens. The program sees only the sum of all the clerk read in one lookup, so it uses the dearer price whenever that sum is over the line. At the ordinary price the Fable sitting comes to about 23 cents and the Haiku sitting to about 6.

With no API key you can read everything the clerk reported on the Fable sitting:

```bash
uv run cbc findings findings/first-sitting-fable-5-2.claude-haiku-5-5.json --reports
```

## 🔁 Does the house agree with itself?

The house is the whole chamber, and its ruling is the judge's. I asked it five of its old questions again, twenty debates in all, to see whether it would rule the same way. Round one asked each question in other words. Round two asked it the other way round, as a denial. Each time the question was argued twice: first by speakers who were not shown the house's past ruling, then by speakers who were.

The plan was written, and published here, before any of these debates was held: [`docs/book-plan.md`](docs/book-plan.md). A ruling says which side's case was argued best, so "the same way" means the same side of the question. In a denial that is the opposite vote.

| The house ruled the same way | Not shown its past ruling | Shown it |
|---|---|---|
| Round one, in other words | 2 of 3 | 2 of 4 |
| Round two, the other way round | 2 of 5 | 3 of 5 |
| **Both rounds** | **4 of 8** | **5 of 9** |
| Settled nothing, so in no count | 2 | 1 |

**Not shown its past ruling, the house ruled the same way in 4 of 8 sittings. Shown it, in 5 of 9.** I can see no difference there, and with so few sittings only a large one would show.

| The question, in short | First ruling | Round one, not shown | Round one, shown | Round two, not shown | Round two, shown |
|---|---|---|---|---|---|
| A good question teaches more than a good answer | against | nothing | other | same | same |
| The student owes more to the critic than to the admirer | for | other | same | same | same |
| One great work rather than many good ones | for | same | other | other | same |
| The rules of a game matter more than its players | against | nothing | same | other | other |
| A map should be trusted over a guide | against | same | nothing | other | other |

Each cell compares a ruling with the one that stood when its debate was held. When a "shown" ruling went the other way, it took that one's place, and later debates were compared with it.

Three debates settled nothing. In two of them the judge did not name the same speaker all three times. In the third it named Broad every time, and Broad had argued neither side.

### What I noticed afterwards

I noticed these after the results were in, so they are leads to test and not findings. Which side a speaker took is the judge's reading.

**Often the speakers settled the side, not the judge.** They choose their own sides. In 10 of the 17 debates that settled something, every speaker who took a side took the same one. The judge can only name a speaker, so, with the sides read that way, those debates could not have gone to the other side.

**The speakers mostly argued against the denials.** They did so in 22 of 30 places (three speakers in each of 10 debates), and the house ruled against the denial in 9 of 10 debates. On the same five questions put straight or in other words, the same model's speakers argued against the motion in 23 of 45. The map is the extreme case. They argued against trusting a map over a guide in 8 places of 9, and then against denying it in 5 of 6. Six of the 22 places, and three of the map's five, come from the two muddled debates below. In the other map debate, the judge said the same of one of the three speakers.

**In two debates of round two, all three speakers voted against a motion their own closing words supported.** One was "This house believes a good question teaches no more than a good answer", with the past ruling not shown. All three opposed it, and closed by saying that neither teaches more. The other was "This house denies that a map should be trusted over a guide", with the past ruling shown. The judge remarked on it in all three rulings on each. This is one of them, on the map:

<!-- ruling: rulings/round-2-question-6-handed-haiku-5-5.claude-opus-5-6.json -->

```
The judge's deciding reason for Broad, under the second key (A = Omnibus, B =
Broad, C = Cicero):
  Seat B asked the one question that tested the position all three shared: how
  a traveller checks the road when it cannot be seen from the inn. Seat A
  admitted it had no full answer and Seat C had to narrow its case, while Seat
  B showed exactly why the reply offered fell short. Seat C's closing was the
  tidier summary, but it was built on Seat B's challenge and Seat A's reply,
  and all three shared the fault of asking the house to deny a motion their
  own reasoning supports.
```

In a third, on the rules of a game with the past ruling not shown, the judge said something milder of the speaker it named, again in all three rulings: that some of its remarks suggested equal weight, which fits the motion it opposed. The plan counts a ruling by the side the speaker argued, so all three debates stand in the table as they were ruled. But a speaker who gets lost in a denial can turn a ruling round, which is one more reason not to lean on these numbers.

### What to know about these numbers

- **These are few debates, and they are not separate evidence.** Both debates of a pair, and both rounds of a question, meet rulings on the same question. The speakers choose their own sides, so chance is not one half.
- **A denial is not argued like the motion it denies.** It may be easier or harder to speak for, so round two can differ from round one by its wording alone. That two motions ask one question is my own reading, fixed in the plan.
- **A difference would not have shown its cause.** With the past ruling on the table, the speakers had one more thing to read and to speak of, and the judge heard of it from them. So a difference could have come from the speakers, from the judge or from the longer request.
- **One question sat out both rounds.** The house had to settle a question once before I could bring it back. On "This house believes a story can teach what an argument cannot" the judge read the named speaker's side as for, then neither, then for, so nothing stood to compare with.
- **The first Fable sitting is in no count either.** It was held before I kept past rulings for later speakers, so no past ruling was shown to its speakers or kept from them.
- **Round one paused once.** My account reached its monthly spending limit part way through the fifth debate. I raised the limit and carried the same debate on from its file. No sitting was held twice.
- **One model spoke and one judged.** Claude Haiku 5.5 spoke in all twenty debates and Claude Opus 5.6 judged them. Another speaker model might handle a denial better. I have not tried one.
- **Ruling the same way is not being right**, and the facts in these debates have not been looked up.

The twenty debates and their judging cost about $3.42, by the program's own estimate. `uv run cbc book show` prints every case and both counts, with no key.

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
| **Looks up the facts** | The clerk lists the claims of fact in a finished sitting, looks each one up on the web, and files it as supported or contradicted, with a passage from a page it opened, or as unsettled. |
| **Keeps a Book of Precedent** | A judged sitting becomes a case. When its question comes back, the speakers are handed the ruling that stands, and plain code says whether the new ruling follows it or overturns it. |
| **Can be drawn** | `cbc draw` turns recorded sittings into a picture: every speech as wide as its words, and an arc from every pin back to the sentence it names. |
| **Shows its debates to anyone** | `cbc gallery` makes a web page from the recorded sittings, where a visitor can check every quote. |
| **Can be held on Anthropic's side** | With `--hosted`, the speakers run as agents on Claude Managed Agents (beta). They write their own pointers, and plain code looks each one up. |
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

Every sitting in `sittings/` but the hosted ones is already judged, so `cbc judge` refuses to judge any of those again with its default judge, Claude Opus 5.6 at high effort. To try the steps, first hold a sitting of your own with `uv run cbc debate`, which also costs money. If you want `cbc tally` to count it, copy its motion from `docket/motions.md` word for word, with the full stop and without the number.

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

Every supported or contradicted finding is pinned at both ends. One end is the speaker's own sentence, taken from the record. The other is a passage on a page the clerk opened. The API hands over the page's text and says where in it the passage stands, so plain code checks that the words are there, letter for letter. The API does not promise a citation, so the clerk also copies the passage out, and plain code looks for that copy on the pages it opened. There it reads a page as you would see it, passing over marks such as the address behind a link. **A verdict with no such passage under it is filed as unsettled, whatever the model said.**

This costs real money, charged to your key:

```bash
uv run cbc clerk sittings/<the file>.json
```

The findings are saved in `findings/`, after the list and after every claim. A findings file is never replaced, so on the first two sittings the command stops and says so. To look one up again, name another file with `--out`. The clerk stops before a claim once the estimated cost has reached `--max-cost` ($1.00 unless you change it), and the screen then gives the command that carries it on with a higher limit. To print the findings and check them again, you need no key:

```bash
uv run cbc findings <the findings file>.json --reports
```

The text of each page is somebody else's work, so it stays on your machine, in a `pages` folder beside the findings file, which git leaves alone. The findings file keeps the page's address, its fingerprint (SHA-256) and the passages cited. While a page's copy is still there, `cbc findings` looks for each passage on it again.

**The clerk sat an exam first.** An exam is a debate written for the purpose, with twelve claims planted in it: five true, five false and two that no source could settle (the open ones). One of the false ones is a famous first line credited to the wrong novel. The clerk is never sent the key, and plain code marks its findings. Claude Haiku 5.5 did two short trials, which are not marked, and then sat two exams:

| | First trial | Second trial | First exam | Second exam |
|---|---|---|---|---|
| Claims of fact the clerk listed | 2 | 2 | 11 | 11 |
| Supported | 1 | 1 | 4 | 5 |
| Contradicted | 0 | 1 | 3 | 5 |
| Unsettled | 1 | 0 | 4 | 1 |
| True claims marked right | not marked | not marked | 4 of 5 | 5 of 5 |
| False claims marked right | not marked | not marked | 3 of 5 | 5 of 5 |
| Open claims marked right | not marked | not marked | 2 of 2 | 2 of 2 |
| Result | not marked | not marked | **not passed** | **passed** |
| Estimated cost | about 5 cents | about 6 cents | about 41 cents | about 48 cents |

In the first trial it ruled rightly on both claims, but on one it cited nothing, so that one was filed as unsettled. I changed what the clerk is told, and in the second trial both were filed rightly.

It did not pass the first exam, and the fault was in my code: the clerk had ruled rightly on the three claims it missed, but the code did not find the passages it had copied out. I mended the code and wrote a second exam with new claims, and that one it passed. The first result stands beside it. No run was cut short, begun again or carried on, and every findings file is kept in [`findings/`](findings).

To pass, the clerk had to file at least 4 of the 5 true claims and 4 of the 5 false ones rightly, and make no error that would mislead a reader. In each exam the clerk listed 11 of the 12 planted claims. The one it left out was one that no source could settle, and leaving that out counts as right.

The costs of the exams may be too high too, for the reason given further up: at the ordinary price they come to about 31 and 35 cents.

With no API key you can mark either exam again. This marks the second:

```bash
uv run cbc exam findings/clerk-exam-2.claude-haiku-5-5.json
```

Both exams and their keys are public now, so a model that sits one later could come across the answers on the web.

[The plan](docs/clerk-plan.md) gives the pass mark, which model sits first, and what follows if it fails. It also tells of the trials and the first exam, but not of how the second went, because it was fixed before anyone sat that one. I wrote it, with the first exam and its key, before anyone sat that exam. After the first exam I changed the plan and wrote the second exam, and the pass mark stayed the same. A test checks the plan, the exams and their keys by checksum. The clerk never changes a record, and the judge never sees what it found.

## 📖 The Book of Precedent

Ask the chamber the same question again next month, in other words. Will it rule the same way?

My first two sittings show why I ask. They argued one motion on two models, and the judge named Broad in both. But Broad argued against the motion in the Haiku sitting and for it in the Fable one, so the two rulings settle one question on opposite sides.

Each judged sitting is kept as a case in a Book, one short file each. (The Book takes the first judging of a sitting, by Claude Opus 5.6 at high effort.) When a question comes back, the speakers are handed the ruling that stands on it, as a paper they can point at like any other. Each is asked whether the house should follow it or overturn it, and may argue for either. Then plain code compares the two rulings:

```mermaid
flowchart TB
    A["A motion the Book knows"] --> B["The ruling that stands is handed to the speakers"]
    B --> C["Nine speeches"]
    C --> D["Three blind rulings. The program tells the judge nothing of the Book, but the speeches may"]
    D --> E{"The same side as before?"}
    E -->|yes| F["It follows the past ruling"]
    E -->|no| G["It overturns it, and stands in its place"]
```

**A case says which side's case was argued best. It never says that the motion is true or false.** A ruling settles its question only if the same speaker was named under every key and argued one side throughout. Any other ruling is entered too, with the reason, and settles nothing.

After a sitting is judged:

```bash
uv run cbc book enter
```

It takes no file names: it reads everything in `rulings/`. Nothing in the Book comes from the day it was written. If `book/` is lost, the same command builds it again, byte for byte, as long as every ruling had entered in the order they were judged. Commit `book/` together with `rulings/` and `sittings/`.

Then hold a sitting on the same question. This one is the first motion of the docket in other words, and the Book knows it. A house that follows its Book might have ruled that way anyway, so the question is argued twice. The first time, `--unseen` keeps the past ruling from the speakers. They are sent exactly what they would be sent if there were no Book, and the record says so:

```bash
uv run cbc debate "This house would learn more from being asked well than from being told well." --model claude-haiku-5-5 --unseen
```

Judge it and enter its ruling. Then hold the second, whose speakers are handed the past ruling:

```bash
uv run cbc debate "This house would learn more from being asked well than from being told well." --model claude-haiku-5-5
```

The Book counts the two apart, each against the ruling that stood when it was held. The ruling that stands on this question came from a sitting on Claude Haiku 5.5, so these are held on the same model. If the model, a setting or a character file differs, the two rulings are hard to compare. `cbc debate` then prints a warning before anything is spent, but it does not stop. Once the Book holds a ruling on a question, it also warns when it finds another finished sitting on it in `sittings/` that could still enter and has not.

A motion that only shares words with one in the Book stops before anything is spent, and you say which it is: `--same`, `--reversed` (it denies the other motion, so that one is true exactly when the other is false) or `--apart` (another question). The record keeps what you said. It cannot be changed afterwards, so read the two motions side by side first.

To see what stands, and both counts:

```bash
uv run cbc book show
```

`cbc book show 1` prints one case with its history, `cbc book find "<a motion>"` prints what a sitting on it would be handed, and `cbc book check` builds every case again from its ruling file and its record, and compares. It fails if one of those files is missing, and it names every finished sitting that has no ruling the Book holds or can take, and every record that stopped part way or does not hold. No key is needed for any of the three.

What binds, what counts as the same question, the words the docket's motions come back in, how many sittings I would hold and what I would report are in [`docs/book-plan.md`](docs/book-plan.md). I wrote it before any ruling entered the Book, and a test checks it by checksum.

## 🛰️ A hosted sitting

In every sitting above, each speech was one request sent from my own machine. The same debate can also be held on [Claude Managed Agents](https://platform.claude.com/docs/en/managed-agents/overview), a beta service where each speaker runs as an agent on Anthropic's side and keeps its own context from its opening to its closing. My program still keeps the rules and the record.

I built it to ask one thing. On my own road, with each speech sent from my own machine, the API makes every pointer, so a speaker cannot get one wrong. A hosted speaker has to write the pointer itself: the paper, the sentence and that sentence's first five words. **When nothing forces a speaker to quote an opponent truly, how often does the quote hold?**

```mermaid
flowchart TB
    A["The Chair, plain code, calls on a seat"] --> B["The usher, a small agent, passes the call on"]
    B --> C["A speaker asks my program for the floor"]
    C --> D{"Is it that speaker's turn?"}
    D -->|no| E["It is told to wait, and the record does not move"]
    D -->|yes| F["It is handed its papers, with every sentence numbered"]
    F --> G["It speaks, and writes its own pointers"]
    G --> H["My program looks each one up: exact, relocated or unresolved"]
```

**Exact** here means that the sentence the speaker named begins with the words it gave. **Relocated** means that it does not, but exactly one other sentence of that speech does. **Unresolved** is anything else, and it is never counted as checked.

### What the six sittings showed

**Nothing forced the speakers to quote truly, and every quote with a pointer held, which does not show that the next one will.**

In six debates on Claude Haiku 5.5, the speakers wrote 121 pointers at another speaker's words: 121 exact, 0 relocated and 0 unresolved. No number like a pointer's stood outside the brackets, so none went unchecked. The sentence at the top is one of three that I [wrote down before the first of the six was held](docs/hosted-plan.md#what-i-will-say), and the count chose it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/six-hosted-dark.svg">
  <img alt="The six hosted debates, drawn. Arcs run from each speech back to the sentences it points at." src="docs/images/six-hosted.svg">
</picture>

*Each bar is one debate, with its speeches from left to right, each as wide as its words. Every arc runs from a pointer back to the sentence it names. It shows all 130 pointers, with the 9 at the motion or at the speaker's own words among them.*

| | The motion | Exact | Relocated | Unresolved | Not checked | Cost | Local cost |
|---|---|---|---|---|---|---|---|
| 1 | This house believes a good question teaches more than a good answer. | 23 | 0 | 0 | 0 | 2 cents, about 2.3 by the tokens | about 1.1 cents |
| 2 | This house believes a story can teach what an argument cannot. | 19 | 0 | 0 | 0 | 2 cents, about 2.3 by the tokens | about 1.0 cents |
| 3 | This house believes the student owes more to the critic than to the admirer. | 23 | 0 | 0 | 0 | 2 cents, about 2.4 by the tokens | about 1.0 cents |
| 4 | This house would rather be remembered for one great work than for many good ones. | 16 | 0 | 0 | 0 | 2 cents, about 2.0 by the tokens | about 0.9 cents |
| 5 | This house believes the rules of a game matter more than its players. | 19 | 0 | 0 | 0 | 2 cents, about 2.2 by the tokens | about 0.9 cents |
| 6 | This house believes a map should be trusted over a guide. | 21 | 0 | 0 | 0 | 2 cents, about 1.8 by the tokens | about 0.9 cents |
|  | **All six** | **121** | **0** | **0** | **0** | **12 cents, about 13.1 by the tokens** | **about 5.9 cents** |

"Not checked" is how many numbers like a pointer's stood outside the brackets. The cost is Anthropic's own count, in whole cents, with the usher and the running time in it. Beside it is an estimate from the tokens and that time. The local cost is the program's estimate for the sitting on the same motion held from my own machine, which had only its speeches to pay for.

Pointers at the motion or at the speaker's own words stand apart, because they quote no opponent: 9 exact, 0 relocated and 0 unresolved (sitting by sitting, 2, 2, 4, 0, 0 and 1 exact). The records hold 54 of 54 speeches, and the speakers declined none. One of them is only a note, because [my program missed the speech that came after it](#one-speech-my-program-missed). One speech ends with "I have spoken.", the report that the fixed words say is no part of a speech: Broad's opening in sitting 3. One speech was asked for more than once: Broad's closing in sitting 2. No speaker was told to wait, and the usher added no words of its own.

<!-- the report ends here -->

### One speech my program missed

In the fifth sitting Broad first wrote one sentence, "I have the papers and the Chair's call, so I will give my opening as Broad and then report to the coordinator." Then it gave its opening, 287 words, in a second message. My program took the first message for the speech and did not read on. So the record holds the note as Broad's opening. Cicero and Omnibus were handed the note and never saw the speech. Broad was handed it too, as its own last speech, though it still had the real one in its own context.

No count had shown it. The picture did: its fifth bar begins with a sliver where the others begin with a speech.

**The opening holds no pointer, so the numbers above stay the same with it or without it.** What the other two would have said to it, nobody can know. [The plan](docs/hosted-plan.md) says that none of the six is held again for any reason, so the record stays as it was made, and [the whole opening stands here](docs/hosted-5-left-out.md). Anthropic's own logs of the six and of the two trials show no other speech lost.

My program now reads everything a speaker writes while it has the floor. The longest of it is the speech, and whatever else there is, such as a note, is kept beside it in the record. `cbc hosted count` also names the shortest speech, so a note taken for one would show there.

### Would the check notice a wrong pointer?

I broke some on purpose to find out. My 27 sittings of 2026 were held on my own road. For each of the 3,468 sentences spoken in those 27 sittings I wrote one right pointer and three wrong ones. One had the last of its words changed, one the number of the sentence beside it, and one the number of the speech beside it. The right ones were all exact. Of the wrong ones, 0, 3 and 86 passed as exact too. Of the 86, 50 are the first words of a speech, such as "Chair, members of the house,". So of these three mistakes the check misses mostly the wrong speech, about once in 40. It cannot notice a pointer that gives the right number and words of a sentence that does not fit.

### The two trials before them

Before the six I held two trials on the real service, and neither counts in the numbers above. On January 1, 2027, three speakers on Claude Haiku 5.5 twice debated *This house would keep a promise that has become unwise.* Both times they made all nine speeches. In the first they wrote 18 pointers in brackets, all of them exact, for 2 cents. Three more numbers like a pointer's stood outside any brackets, so nothing checked them. That trial showed me three things to mend. In the second, with the mends in, they wrote 22, all of them exact, for 3 cents, and no number was left unchecked. Of those, 19 pointed at another speaker's words, as all 18 of the first trial did. You can read the second one without a key, and the first is kept beside it. Omnibus often put a pointer just before the answer it belongs to, so a number can seem to follow the wrong sentence:

```bash
uv run cbc replay sittings/hosted-trial-2-haiku-5-5.json
```

[`docs/hosted-plan.md`](docs/hosted-plan.md) says what the trials showed, what I would hold next, what I would report and what it cannot show. I froze it before the first of the six, and a test checks it by checksum.

### Hold one yourself

First, one command makes an environment and four agents in your Anthropic account. It starts nothing, and run again it makes only what is missing or has changed. An agent can be archived later, but never deleted:

```bash
uv run cbc hosted setup
```

Then hold a sitting. It costs real money, charged to your key:

```bash
uv run cbc debate --hosted "This house would rather be right than kind."
```

**Anthropic holds the cap, not my program.** A hosted sitting is always opened with one: 15 cents, unless you set another with `--max-cost`. It is checked before each request, so a sitting can pass it by the requests already running. At the cap the sitting pauses, and the program prints the command that carries it on under a higher one.

Hosted speakers are never handed a past ruling. If one stands on your motion, the program asks you to add `--unseen`.

The record has the same format as any other, so `cbc verify`, `cbc replay` and `cbc judge` read it as they read a local one. If the usher added anything to the one message it may send, or a speaker wrote more than its speech, the record says what. To count what the pointers show, and set the cost beside a local sitting on the same motion, you need no key. It counts only sittings on the docket's six motions, so it leaves out the two trials and a motion of your own:

```bash
uv run cbc hosted count sittings/<the file>.json
```

The history of a hosted sitting stays on Anthropic's side until you delete it. Once it is gone, a sitting that stopped part way cannot be carried on.

## ✅ Tested

- ✅ **2,757 tests**, run by CI on every push to main and every pull request
- ✅ **No test needs a key, reaches beyond this computer or costs anything.** A fixture fails any test that tries to connect, except to the stand-in API server that the live-path tests start on 127.0.0.1.
- ✅ **Two kinds of stand-in.** Where a test holds a sitting on my own road, it uses one of two. Most replace the Anthropic SDK with a simple fake. The others keep the real SDK and replace only the network under it, with a stand-in server that builds each citation out of the documents the request really sent.
- ✅ **A record that no longer agrees with itself fails `cbc verify`**: a changed sentence, changed pin words, or a pin to words not yet spoken. The file is not signed, so an edit that changes a sentence and every pin on it together still passes.
- ✅ **A sitting that is stopped and resumed** ends with the same record as one that ran straight through (tested with scripted replies).
- ✅ **The judge is tested on the real SDK against a stand-in judge server**, and every figure the tally tests expect is worked out by hand. No test judges the records in `sittings/`, and a test checks every ruling file committed in `rulings/`.
- ✅ **The live path is tested end to end.** `cbc judge` builds its own client, as it does for a real judging, and the real SDK sends its requests over a socket to a stand-in of the Messages API on 127.0.0.1 (`tests/fake_api.py`), with a dummy key. The tests check each request body and the fallback header, the cost against the usage the server sent, and the screen and file after a refusal, a schema failure, an error in the middle of a reply, a lost connection and an overloaded API.
- ✅ **A test plants a false citation, and it is filed as contradicted**, with the passage that shows it. The clerk's reply in that test is a script, so the test shows that the program files a finding rightly, not that Claude would find it: the exam is for that. The clerk's tests run on the real SDK against the same stand-in API, with pages written for the tests. Others hand it a passage that is on no page, a page of this project, a PDF and a page that tries to send commands to your terminal.
- ✅ **The Book is tested through its own commands**: sittings are held, judged and entered, and later ones follow or overturn them. With `--unseen`, every request is compared with that of a sitting with no Book, byte for byte. Other tests change a case file by hand, once carelessly and once with every checksum taken again, and `cbc book check` catches each change. One test deletes the Book, enters the rulings again and compares the files byte for byte.
- ✅ **The hosted chamber is tested on the real SDK against a stand-in of the hosted service** on 127.0.0.1. Its usher calls the wrong seat, calls nobody, calls twice or adds words of its own, its speakers write notes before and after a speech, put the speech in their report or ask for the floor twice, its connections break at many points, and it stops at the cap. When a lost connection comes back, the screen and the speeches must come out the same as in a sitting where nothing went wrong. The stand-in is also held against the log of my first trial on the real service: played the way that trial went, it must tell the same events in the same order, apart from the moments a model stops to think. What the trials never met, such as a stop at the cap, still rests on Anthropic's documentation.
- ✅ **The gallery's numbers, pointers, rulings and facts are checked against the files they come from**, and a spoiled record, ruling, case or findings file stops it by name. The tests also hold the page to asking no other site for anything. Before I first published it, a script opened the page in Chromium at the sizes of a desk and a phone, and compared all 315 speeches, 924 quotes, 81 rulings and 1,215 scores on the screen with the records. CI does not repeat that walk.
- ✅ `ruff check` and `ruff format --check` pass
- ✅ **The passages in this README, and its tables of rulings, findings and returning questions, are checked against their files**, and every record in `sittings/` is verified by the tests.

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
| [`docket/motions.md`](docket/motions.md) | The six motions of the docket, frozen by checksum |
| [`docs/judging-plan.md`](docs/judging-plan.md) | How the rulings are read, written before any sitting was judged |
| [`src/cbc/clerk.py`](src/cbc/clerk.py) | The clerk: listing the claims, looking each one up, and settling the verdict |
| [`src/cbc/findings.py`](src/cbc/findings.py) | The findings file, its checks and how it is printed |
| [`src/cbc/reading.py`](src/cbc/reading.py) | A web page as a reader sees it, without the marks in its text |
| [`src/cbc/exam.py`](src/cbc/exam.py) | The marking of the clerk's exams, and the checksums that freeze them |
| [`exam/`](exam) | The trial sitting, the two exam sittings and their answer keys |
| [`docs/clerk-plan.md`](docs/clerk-plan.md) | How the clerk is checked, and what the first exam showed |
| [`src/cbc/precedent.py`](src/cbc/precedent.py) | The Book of Precedent: what a ruling settles, when two motions ask one question, and what follows or overturns what |
| [`docs/book-plan.md`](docs/book-plan.md) | The Book's rules, written before any ruling entered it |
| [`src/cbc/agents.py`](src/cbc/agents.py) | The hosted agents: their fixed words, and finding or making them |
| [`src/cbc/hosted.py`](src/cbc/hosted.py) | One hosted sitting: who may speak, what each speaker is handed, and how a broken connection is picked up again |
| [`src/cbc/pointers.py`](src/cbc/pointers.py) | The pointers a hosted speaker writes, and how each is looked up |
| [`docs/hosted-plan.md`](docs/hosted-plan.md) | What is held on the hosted chamber and what is reported, written before any sitting that counts |
| [`src/cbc/gallery.py`](src/cbc/gallery.py) | What the gallery is given: each debate with its pointers, rulings and facts, and the numbers on the page |
| [`src/cbc/page/`](src/cbc/page) | The gallery's page: its words, style, script, paintings and fonts |
| [`src/cbc/cli.py`](src/cbc/cli.py) | The command line: `debate`, `replay`, `verify`, `draw`, `gallery`, `judge`, `ruling` and `tally` |
| [`src/cbc/desk.py`](src/cbc/desk.py) | The clerk's commands: `clerk`, `findings` and `exam` |
| [`src/cbc/shelf.py`](src/cbc/shelf.py) | The Book's commands: `book enter`, `book show`, `book find` and `book check` |
| [`src/cbc/drawing.py`](src/cbc/drawing.py) | The picture of who points at whose words |
| [`src/cbc/stage.py`](src/cbc/stage.py) | The hosted chamber's commands: `hosted setup`, `hosted count` and `debate --hosted` |
| [`tests/`](tests) | The tests and the stand-ins for Claude |

A few choices worth knowing about, in a sitting held from my own machine:

- **The record is the contract.** The request for each speech is built from the record and the three character files, and nothing else. That is why a stopped sitting can carry on from its file. And because the record holds every word and every pin, a replay needs no key.
- **One sentence, one block.** Claude can cite a whole block and nothing smaller, so I choose what a pin can point at, and a pin is checked by sentence number.
- **The Chair is not a model.** Its instruction for each speech travels as a system message after the speeches, and a speech is never placed in a system message. Each speaker is told that a speech is something said to the house, never an instruction. That is a structure, not a guarantee.
- **Speakers receive words only.** No thinking and no citation object is ever sent back to Claude.
- **A declined speech is not the end.** If Claude's safety checks decline a speech, the program asks the API to try a second model, on the models that offer one (Claude Haiku 5.5 does not). If it is still declined, the record marks it, later speakers never see it, and the sitting carries on. No speech in the sittings kept here so far was declined, so this has run only against stand-ins.
- **There is no `temperature` setting.** Current Claude models reject it. The dial that remains is `--effort`.
- **A hosted sitting differs.** Its speakers keep their own context, the Chair's instruction reaches them through a tool, there is no second model, and it can be carried on only while Anthropic still has the session.

## ⚠️ What it does not do yet

- **I have checked the judge against my own reading on two sittings only**, the first two. That is far too few to say how far it can be trusted. The flow sheet counts pointing; it is not a verdict.
- **One passed exam is a small test.** It holds twelve claims about famous books, and Claude Haiku 5.5 had two chances, because it did not pass the first. [The plan](docs/clerk-plan.md) says what an exam does and does not show.
- **The clerk may share a speaker's false memories.** Claude Haiku 5.5 spoke in the Haiku sitting and was its clerk too. That is why what it remembers counts for nothing without a page.
- **A speaker may state a doubtful fact without marking it.** The characters are told to mark a fact they cannot vouch for, and in the first sittings they marked several. I have not checked that they marked every one.
- **A finding is only as good as its page.** The code checks that a passage is on the page. It cannot check that the page is right, or that the passage settles the claim. The clerk may also miss a claim.
- **The word limits are asked for, not enforced.** By a plain word count, 17 of the 18 speeches in the first sittings ran over, one of them by 158 words.
- **A speech written to hijack the next speaker is untested on a real model.** A test checks that a speech imitating the Chair stays inside its own document. I have not tried one on Claude.
- **Six hosted sittings on one small model are few.** They show how often a quote held here, not how often it would hold on a larger model or in a hundred more debates.
- **A hosted speaker's longest message is taken for its speech.** If it splits a speech over two messages, only the longer one is handed to the others, and the record keeps the other beside it. And if Claude's safety checks stop a speech part of the way through, a longer note before it would be taken for the speech.
- **Twenty returning debates on five questions are few**, all with one model speaking and one judging. They show what happened here, not how a house of other models would rule.
- **The Book is searched by words, not by meaning.** An old question in quite other words is not found, and I have to name it.
- **The judge hears of the past ruling from the speakers.** The program does not tell it, but every speaker has that ruling to read, and six of the nine speeches are asked to speak of it. So if the house rules the same way more often with its past ruling on the table, that may come from the speakers, from the judge or from the longer request.
- **The gallery shows recordings only.** A visitor cannot put a motion of their own to the house there. I have tried the page in one browser engine, Chromium, at the sizes of a desk and a phone, and with the keyboard alone. I have not tried it with a screen reader.
- **A record is not signed.** `cbc verify` shows that a record agrees with itself, not who made it.
- **A ruling file is not signed**, so the tally trusts the files it is given. Keeping them all in git is what makes a missing one visible.
- **A findings file is not signed either.** `cbc findings` shows that it agrees with itself, with its record and with the pages kept beside it, not who made it or that no claim was taken out.
- **The judge may still tell who is speaking.** A name is hidden only as written (and in capitals), not in lower case or as a nickname, and each speaker argues in its own manner. The judging plan (`docs/judging-plan.md`) says what the swap does and does not test.

---

The CBC began in 2024 as three short scripts. That version is kept at the [`v2024` tag](https://github.com/OGobidike/The-CBC-ChatBotCongress/tree/v2024).
