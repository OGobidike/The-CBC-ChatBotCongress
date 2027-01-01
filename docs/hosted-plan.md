# How the hosted chamber is held

On the local road every speech is one request sent from my own machine. This plan moves the debate onto Anthropic's Managed Agents, a beta service where the speakers run as agents on Anthropic's side. My program keeps the rules and the record.

I wrote it before any hosted sitting was held. Two trials followed. I changed it after each, and what changed is said [below](#what-the-trials-showed). Now it is frozen, together with the fixed words the speakers are sent, and a test checks both by checksum.

What this plan says I do, count and report binds me. If a command turns out to do something else than it says here, I put the command right or say so in the README, and what binds me stays as it is.

## The question

On the local road the API itself guarantees every pointer: when a speaker cites an opponent, the cited words come back cut from the record. All 754 pins in the 27 sittings held that way are exact, and that says nothing about the speakers, because they could not have got one wrong.

Hosted agents have no such citations. A hosted speaker has to name the sentence itself, and it can be wrong. It is told to copy the words exactly, and that they are looked up, but nothing forces it to. So:

**When nothing forces a speaker to quote an opponent truly, how often does the quote hold?**

## Who does what

| Part | Who | What it may do |
|---|---|---|
| The Chair | my own code, as before | keeps the order, writes every call, hands out the papers |
| The usher | a small hosted agent, Claude Haiku 5.5 | is told to send the next speaker one message, "Take the floor.", and nothing more |
| Broad, Cicero, Omnibus | three hosted agents, each with its own context | read the papers, speak, and name the sentences they answer |
| The record | my own code | takes down each speech and checks every pointer |

A sitting is one session of the service, and in a session one agent has to call the others. That is the usher. It is a model, so I give it no power. A speaker gets the papers only through a tool that my code answers, and my code answers only the seat whose turn it is. If the usher calls the wrong seat, that speaker is told to wait and the record does not move.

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

Only the words are compared. Punctuation, quotation marks, white space and capital letters make no difference, but an apostrophe inside a word is part of it. A sentence shorter than five words is given whole. Five words are enough: of the 3,468 sentences spoken on the local road, 14 share their first five with another sentence of the same speech. A speaker who gives only three or four is still checked. One or two are too few, since 185 of those sentences share their first two, so such a pointer is unresolved unless they are the whole sentence.

A pointer may name a run of sentences, and the words are then those of the first. Where the run ends is the speaker's word. My code checks only that the speech goes that far.

Whatever stands in double brackets on one line is taken out of the speech. If my code can't read it as one pointer in this form, it is unresolved. Two pointers in one pair of brackets are an example.

A pointer written any other way, such as in single brackets, stays in the speech and is not checked. So the count says how many numbers like 3.5 are left in the speeches. None of the sentences spoken on the local road holds such a number, so each one is most likely a pointer. One written out in words, such as "the fifth sentence of the third speech", is missed.

## The record is the same record

A hosted sitting writes the same format into the same `sittings/` folder, with `hosted` as its runner and one part more: every pointer as its speaker wrote it, the cap, the cost as Anthropic counted it, every time someone had to be asked again or told to wait, and every message in which the usher added words of its own. `cbc verify`, `cbc replay` and `cbc judge` must read it as they read any other. If the hosted beta ever closes, the local chamber stands as it does today.

## The cap

Every hosted sitting is opened with a spending limit that Anthropic itself holds. My program refuses to open one without it. The limit is checked before each request, so a sitting can pass it by the requests already running. At the limit the sitting pauses, and only I can raise it.

On Claude Haiku 5.5 the cap is **15 cents a sitting**.

## What is held

1. **Two trials**, on a motion outside the docket: *This house would keep a promise that has become unwise.* The first was there to show what breaks, and the second to show whether the mends hold. Both are kept and named, and neither is in any count.
2. **Six sittings**, one on each motion of [the docket](../docket/motions.md), in its words and its order. Claude Haiku 5.5 speaks at the same effort, with the same three character files, as in the six local sittings on those motions. The speakers are not shown the house's past ruling, because the speakers in those six had none.

Each of the six is kept and counted, finished or not. None of them is held again, whatever its numbers say and whatever stopped it: the first one opened on a motion is the one that counts. One that stops part way is carried on if it can be, and named if it cannot.

## What the trials showed

The first trial was held on January 1, 2027. All nine speeches were made, and all 18 pointers at another speaker's words were exact. Three more numbers, each of them 1.16, stood in the speeches outside any brackets, and so were not checked. It cost 2 cents. It also showed three faults of mine, which I have mended:

- **A speaker could not look up its own words.** Omnibus named a sentence of Broad's by its number, 1.16, and was right. Broad replied, "I cannot find that sentence in my opening", because I had never handed Broad its own speech with the sentences numbered. So a speaker is now handed its own last speech too.
- **Two speeches ended with "I have spoken."** That is the report a speaker sends the usher when it is done. The fixed words now say that the report is no part of the speech.
- **Two sentences broke when their brackets were taken out.** Cicero wrote "as Omnibus said at" and then a pointer, so without the brackets the sentence stops there. The fixed words now ask for sentences that read whole without the brackets, and for sentence numbers only inside them.

I added two more things after that trial: the paragraph at the top on what binds me, and the second trial itself. The plan had asked for only one trial.

The second trial was held the same day, with the mends in. All nine speeches were made, and all 19 pointers at another speaker's words were exact, for 3 cents. So were three more, one at the motion and two at the speaker's own words. Broad pointed at a sentence of its own last speech and corrected it. No speech ended with a report, no sentence number stood outside the brackets, and no sentence broke off where a pointer was taken out, though one came close. I changed nothing the speakers are sent after it. Two things I saw there are told here and not mended:

- **A pointer can stand in place of the point.** In its closing Cicero wrote "The strongest point still standing is Broad's:" and a pointer, and gave the point itself only after "I accept it in full." Whoever reads the replay finds Broad's sentence under the speech. Whoever reads only the speech has to work it out.
- **A pointer can stand before the answer it belongs to.** The speakers are told to put it straight after, and Omnibus often put it just before. In its closing, the pointer at Broad's doctor stands just before "The doctor analogy". My code checks whether a pointer's words are exact, and not where it stands.

Before the freeze I settled what this plan had left open: only an exact pointer counts as a quote that holds, none of the six is held again for any reason, every pointer that is not exact is listed, and my answer is written out for each way the numbers can fall. I also promised one more count, of speakers told to wait, and added limits at the end. The rest I only said more exactly. I had seen both trials when I did this, and every pointer checked in them was exact.

## What is reported

For each of the six sittings, and for all six together:

- how many pointers at another speaker's words were exact, relocated and unresolved. This is the figure that speaks to my question. A quote holds when its pointer is exact. A relocated one has true words and a wrong number, and does not count as holding. So my figure is the exact ones out of them all, the six sittings taken together. Each one that is not exact is listed with the results as its speaker wrote it, beside the sentence it named, if there is one;
- the same for pointers at the motion and at what the speaker said earlier, counted apart, because they quote no opponent;
- how many numbers like a pointer's were left in the speeches, and so not checked;
- how many speeches were made, and how many a speaker declined to make. A declined speech is kept as declined, as on the local road, and nobody is asked for it again;
- how many speeches came without anyone being asked twice, how often a speaker was told to wait, and how often the usher added words of its own;
- the cost of the whole sitting as Anthropic counted it, the usher and the running time included. It is given in whole cents, and a sitting may cost only a few, so an estimate from the tokens and the running time stands beside it. So does the cost of the local sitting on the same motion, which had only its speeches to pay for.

A pointer counts as one at another speaker's words, and as unresolved, when my code can't read it or when it names a paper that did not exist yet. Otherwise the paper it names decides which count it is in, even if that number is the mistake.

**They are not judged.** When an old question came back, the house ruled the same way in 4 of 8 debates that were not shown its past ruling, and in 5 of 9 that were. Three more settled nothing. When the same question comes out differently that often, six more rulings could not tell me whether hosting changed anything. `cbc book check` will list the six, and the trials, as sittings with no ruling, and that is true.

## What I will say

I write my answer before any of the six is held, so that the numbers choose it and I do not. It goes by the pointers at another speaker's words, the six sittings taken together, and it stands first in the README's report, word for word:

- **Every one exact:** "Nothing forced the speakers to quote truly, and every quote with a pointer held, which does not show that the next one will."
- **Up to 1 in 20 not exact:** "Nothing forced the speakers to quote truly, and nearly every quote with a pointer held, but not all of them."
- **More than 1 in 20 not exact:** "When nothing forced the speakers to quote truly, more than 1 in 20 of the quotes with a pointer did not hold, so look one up before you believe it."

The line at 1 in 20 is my own choice. Right beside the answer stand the counts of exact, relocated and unresolved pointers, and of the numbers left unchecked. If there is no such pointer at all, I say only that.

## What I left out, and why

- **A grader that sends the work back until it passes.** The service offers one. A speaker who revises until a grader is pleased is no longer debating.
- **The service's own memory store.** The Book of Precedent already keeps what the house has ruled, in files anyone can read. A second copy could fall out of step with it.

## What this does not show

- **A pointer that holds is not a fair answer.** It shows that the speaker knew where the words were, not that it met the point or read it rightly. In the first trial Cicero wrote "Broad's strongest point still standing against me is this:" and pointed at a sentence that begins "The strongest point still against me is Cicero's". That pointer is exact.
- **What has no pointer is not checked**, not even an opponent's words in quotation marks. In the second trial Cicero's closing granted three points and pointed at none of them. So my figure says how often a pointer holds, not how often one is missing.
- **The two roads differ in more than one way.** A hosted speaker names its own sentences, and it also remembers. I can say what happened on each road, not which difference caused it.
- **Six sittings on one small model are few.** They say nothing about a larger one. If every pointer in them is exact, a few in a hundred could still be wrong in the long run. And each sentence is handed over with its number, so copying it is not hard.
- **My example is about a map, and so is the sixth motion.** The fixed words show a pointer at a sentence that begins "A map is only a". I saw this only after the second trial, and left the words as that trial had them. It may affect that one debate.

## What stays on Anthropic's side

Setting up makes one environment and four agents in my account. An agent can be archived but never deleted. Each sitting's history stays there until I delete it. It holds the motion, the character files and the speeches, all of which are public here anyway, and whatever passed between the agents.
