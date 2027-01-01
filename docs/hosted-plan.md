# How the hosted chamber is held

On the local road every speech is one request sent from my own machine. This plan moves the debate onto Anthropic's Managed Agents, a beta service where the speakers run as agents on Anthropic's side. My program keeps the rules and the record.

I wrote it before any hosted sitting was held. A first trial then changed it, and what changed is said [below](#what-the-trial-changed). It may change once more, after a second trial. Then it is frozen, together with the fixed words the speakers are sent, and a test checks both by checksum.

What this plan says I do, count and report binds me. If a command turns out to do something else than it says here, I put the command right or say so in the README, and what binds me stays as it is.

## The question

On the local road the API itself guarantees every pointer: when a speaker cites an opponent, the cited words come back cut from the record. All 754 pins in the 27 sittings held that way are exact, and that says nothing about the speakers, because they could not have got one wrong.

Hosted agents have no such citations. A hosted speaker has to name the sentence itself, and it can be wrong. So:

**When nothing forces a speaker to quote an opponent truly, how often does the quote hold?**

## Who does what

| Part | Who | What it may do |
|---|---|---|
| The Chair | my own code, as before | keeps the order, writes every call, hands out the papers |
| The usher | a small hosted agent, Claude Haiku 5.5 | is told to send the next speaker one message, "Take the floor.", and nothing more |
| Broad, Cicero, Omnibus | three hosted agents, each with its own context | read the papers, speak, and name the sentences they answer |
| The record | my own code | takes down each speech and checks every pointer |

Hosted agents need one of their number to call the others. That is the usher. It is a model, so I give it no power. A speaker gets the papers only through a tool that my code answers, and my code answers only the seat whose turn it is. If the usher calls the wrong seat, that speaker is told to wait and the record does not move.

The usher could still slip words of its own into the message it passes on, and I cannot stop that. So every such message is kept in the record, and counted.

Apart from the service's own way of passing messages between agents, they get no other tool: no web, no files, no shell, no helpers of their own.

**What is new for the speakers.** On the local road, each speech is a fresh request and the speaker knows only the record. A hosted speaker keeps its own context for all three rounds, so it can remember what it was thinking when it opened. It is handed the motion and the speeches made so far when it opens. After that it is handed its own last speech and every speech made since.

## How a pointer is made and checked

Every paper has a number: the motion is paper 0, the first speech is paper 1, and so on. Every sentence in it has one too. After a passage that answers someone, the speaker writes the paper, the sentence and that sentence's first five words. This one points at the fifth sentence of the third speech:

    My friend has already granted it. [[3.5 "A map is only a"]]

My code takes the mark out of the speech, looks the sentence up, and keeps a pin in the record:

- **exact:** that sentence of that paper begins with those words;
- **relocated:** it does not, but exactly one other sentence of the same paper does;
- **unresolved:** anything else. It is shown, and never counted as checked.

Only the words are compared. Punctuation, quotation marks, white space and capital letters make no difference. A sentence shorter than five words is given whole. Five words are enough: of the 3,468 sentences spoken on the local road, 14 share their first five with another sentence of the same speech. A speaker who gives only three or four is still checked. One or two are too few, since 185 of those sentences share their first two, so such a pointer is unresolved unless they are the whole sentence.

A pointer may name a run of sentences, and the words are then those of the first. Where the run ends is the speaker's word. My code checks only that the speech goes that far.

Whatever stands in double brackets on one line is taken out of the speech. If my code can't read it as one pointer in this form, it is unresolved. Two pointers in one pair of brackets are an example.

A pointer written any other way, such as in single brackets, stays in the speech and is not checked. So the count says how many numbers like 3.5 are left in the speeches. None of the sentences spoken on the local road holds such a number, so each one is most likely a pointer. One written out in words, such as "the fifth sentence of the third speech", is missed.

## The record is the same record

A hosted sitting writes the same format into the same `sittings/` folder, with `hosted` as its runner and one part more: the cap, the cost as Anthropic counted it, every time a speaker or the usher had to be asked again, and every message in which the usher added words of its own. `cbc verify`, `cbc replay` and `cbc judge` must read it as they read any other. If the hosted beta ever closes, the local chamber stands as it does today.

## The cap

Every hosted sitting is opened with a spending limit that Anthropic itself holds. My program refuses to open one without it. The limit is checked before each request, so a sitting can pass it by the requests already running. At the limit the sitting pauses, and only I can raise it.

On Claude Haiku 5.5 the cap is **15 cents a sitting**.

## What is held

1. **Two trials**, on a motion outside the docket: *This house would keep a promise that has become unwise.* The first was there to show what breaks, and the second is there to show whether the mends hold. Both are kept and named, and neither is in any count.
2. **Six sittings**, one on each motion of [the docket](../docket/motions.md), in its words and its order. Claude Haiku 5.5 speaks at the same effort, with the same three character files, as in the six local sittings on those motions. The speakers are not shown the house's past ruling, because the speakers in those six had none.

Each of the six is kept and counted, finished or not. None of them is held again because of what its numbers say. One that stops part way is carried on if it can be, and named if it cannot.

## What the trial changed

The first trial was held on January 1, 2027. All nine speeches were made, and all 18 pointers at another speaker's words were exact. Three more numbers, each of them 1.16, stood in the speeches outside any brackets, and so were not checked. It cost 2 cents. It also showed three faults of mine, which I have mended:

- **A speaker could not look up its own words.** Omnibus named a sentence of Broad's by its number, 1.16, and was right. Broad replied, "I cannot find that sentence in my opening", because I had never handed Broad its own speech with the sentences numbered. So a speaker is now handed its own last speech too.
- **Two speeches ended with "I have spoken."** That is the report a speaker sends the usher when it is done. The fixed words now say that the report is no part of the speech.
- **Two sentences broke when their brackets were taken out.** Cicero wrote "as Omnibus said at" and then a pointer, so without the brackets the sentence stops there. The fixed words now ask for sentences that read whole without the brackets, and for sentence numbers only inside them.

The paragraph at the top on what binds me was added after that trial too.

## What is reported

For each of the six sittings, and for all six together:

- how many pointers at another speaker's words were exact, relocated and unresolved. This is the figure that speaks to my question;
- the same for pointers at the motion and at what the speaker said earlier, counted apart, because they quote no opponent;
- how many numbers like a pointer's were left in the speeches, and so not checked;
- how many speeches were made, and how many a speaker declined to make. A declined speech is kept as declined, as on the local road, and nobody is asked for it again;
- how many speeches came without anyone being asked twice, and how often the usher added words of its own;
- the cost of the whole sitting as Anthropic counted it, the usher and the running time included. It is given in whole cents, and a sitting may cost only a few, so an estimate from the tokens and the running time stands beside it. So does the cost of the local sitting on the same motion, which had only its speeches to pay for.

A pointer counts as one at another speaker's words, and as unresolved, when my code can't read it or when it names a paper that did not exist yet.

**They are not judged.** When an old question came back, the house ruled the same way in 4 of 8 debates that were not shown its past ruling, and in 5 of 9 that were. When the same question comes out differently that often, six more rulings could not tell me whether hosting changed anything. `cbc book check` will list the six, and the trials, as sittings with no ruling, and that is true.

## What I left out, and why

- **A grader that sends the work back until it passes.** The service offers one. A speaker who revises until a grader is pleased is no longer debating.
- **The service's own memory store.** The Book of Precedent already keeps what the house has ruled, in files anyone can read. A second copy could fall out of step with it.

## What this does not show

- **A pointer that holds is not a fair answer.** It shows that the speaker knew where the words were, not that it met the point.
- **The two roads differ in more than one way.** A hosted speaker names its own sentences, and it also remembers. I can say what happened on each road, not which difference caused it.
- **Six sittings on one small model are few.** They say nothing about a larger one.

## What stays on Anthropic's side

Setting up makes one environment and four agents in my account. An agent can be archived but never deleted. Each sitting's history stays there until I delete it. It holds the motion, the character files and the speeches, all of which are public here anyway, and whatever passed between the agents.
