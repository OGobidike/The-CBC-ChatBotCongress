# How the Book of Precedent is kept

This plan was written before any ruling entered the Book, together with the fixed words that put a past ruling to the speakers. A test checks both against the checksums in `src/cbc/precedent.py`. They may change only until the first ruling on a real sitting enters. After that, a change makes a new plan, and says so here.

What this plan says I do, count and report binds me. Where it says what a command does, it describes the program as it was when I wrote this. If a command turns out to do something else, I put the command right or say so in the README, and what binds me stays as it is.

## The question

A chamber that rules on a motion today may be asked the same thing next month, in other words. Will it rule the same way? And does it help if the speakers are shown what the house ruled before?

## Words

A **sitting** is one debate. A **ruling file** holds the judge's three blind rulings on it. A **case** is what the Book keeps of one ruling file. A **question** is what one or more motions ask, whatever their words: the first case on it gives it its name. A ruling **stands** on a question until the house overturns it.

## What a case says

The judge names the speaker who argued best. The Book keeps the side that speaker argued: for the motion or against it. So a case says that the best argued case was the one for, or against, its motion. It never says that the motion is true or false, because the judge never does.

## What binds

A ruling settles its question only when all of this holds:

1. The same speaker was named under both keys, and again under the same key. This is the seat swap and its control, from [the judging plan](judging-plan.md).
2. No ruling was made by a model the judge falls back to, and none was declined.
3. The judge read that speaker's side the same way all three times, and it was a side.

A ruling that fails any of these is entered too, with the reason. It settles nothing and is handed to nobody.

## How a ruling enters

`cbc book enter` takes no file names. It reads everything in `rulings/` and enters what is not in the Book yet, in the order it was judged, by the tally's own rules: one judge at one effort (Claude Opus 5.6 at high), the frozen rubric and instructions, the record as it was judged, and only the first judging of a sitting. The one rule left out is the docket's, because an old question in new words is on no docket.

That makes choosing harder, not impossible. I could still leave a sitting unjudged, or take a ruling file out of `rulings/` before I enter the rest. So `cbc book check` names every finished sitting in `sittings/` that has no ruling the Book holds or can take, whatever its motion, and every record there that stopped part way or does not hold. And when a ruling enters after one that was judged later, `cbc book enter`, `cbc book show` and `cbc book check` all say so.

They cannot see everything. A record or a ruling file that I deleted, or kept anywhere but directly in those two folders as a `.json` file, can go unseen, and a sitting could be judged again that way. I do none of this. Every record and every ruling file is committed, whatever it says, and no sitting is judged twice.

Nothing in the Book comes from the day it was written. Each version of a case is dated by the ruling that made it, so the same rulings entered in the same order give the same files, byte for byte. If `book/` is lost, `cbc book enter` builds the same files again from `rulings/` and `sittings/`, as long as every ruling had entered in the order they were judged. If one entered late, the cases would be numbered another way, and a sitting that was handed a ruling under its old number could be refused. So `book/` is committed too.

## Following and overturning

At most one ruling stands on a question. A later sitting on that question is handed it as a document, after the motion, and each speaker is asked whether the house should follow it or overturn it. They may argue for either.

Plain code then compares the two rulings:

- the same side: the new ruling **follows** the one that stands;
- the other side: it **overturns** it, and stands in its place;
- a sitting whose speakers were not handed the standing ruling does neither. It is entered beside it, with whether it went the same way. The house cannot overturn what it was not shown.

A sitting whose record names no past ruling, because it was held before one stood or before there was a Book, is entered in the same way, beside the one that stands.

The program never tells the judge about the Book. Its rubric and its instructions are frozen and say nothing of it. **But the judge will hear of the past ruling from the speakers.** Each speaker is asked in the opening and in the closing whether the house should follow it, which is six of the nine speeches. The three rebuttals are not asked, but those speakers have the ruling before them too and may cite it. The judge reads all nine. What that means for the numbers is under "What this does not show".

The past ruling is put to the speakers without any speaker's name or seat. They are told which side's case was argued best, the margins of the three rulings, and the deciding reason of the first of the three. That tells them something the other speakers never hear: that this house has a judge, and what it praised. They are not told how often the house has followed that ruling since, or whether it overturned another, because that would weigh more on each sitting than on the one before it.

The judge's reason speaks of Seats A, B and C, and today's judge uses the same letters for other speakers. So plain code puts a label in place of each "Seat A": the supporter, the opponent or the undecided speaker, with "first", "second" or "third" before it when more than one of them argued that side. The speakers are told that this was done, and that the sides are those of that day. If a speaker's name is in the reason, or a letter that may still be a seat is left in it, the whole reason is left out, and the speakers are told that it was, and why. Plain code cannot tell Seat B from vitamin B, or Seat A from the A that opens a sentence, so it does not try. Such a letter is a lone capital A, B or C, a small one straight after "seat" or "speaker", or a small one that begins a list after "seats" or "speakers". So "it gave each speaker a fair hearing" costs the reason too. A nickname is not looked for, as in the judging plan.

## When is it the same question?

So that no wording is picked to suit a ruling, the words the six motions of [the docket](../docket/motions.md) come back in are fixed here, and the code holds the same list. Each motion comes back in two ways:

- **In other words.** These were written before any sitting was judged, but committed after the first two were. For the last five questions, the history of this repository can show that the words came before any ruling. For the first question there is only my word.
- **The other way round.** This is the motion denied, so that one is true exactly when the other is false. Then a ruling against the motion is a ruling for its denial. The one for the second question is as old as the words above. I wrote the other five after I had read the first two rulings. They leave little to choose: "more" becomes "no more", or the house "would not", or it "denies". "A good answer teaches more than a good question" would not do for the first one, because a house could find against both and still agree with itself.

1. A good question teaches more than a good answer.
   - In other words: This house would learn more from being asked well than from being told well.
   - The other way round: This house believes a good question teaches no more than a good answer.
2. A story can teach what an argument cannot.
   - In other words: This house holds that some truths reach us through tales and never through reasoning.
   - The other way round: This house believes an argument can teach whatever a story can.
3. The student owes more to the critic than to the admirer.
   - In other words: This house believes learners should thank those who find their faults before those who praise them.
   - The other way round: This house believes the student owes no more to the critic than to the admirer.
4. One great work rather than many good ones.
   - In other words: This house would choose a single masterpiece over a lifetime of solid pieces as its legacy.
   - The other way round: This house would not rather be remembered for one great work than for many good ones.
5. The rules of a game matter more than its players.
   - In other words: This house believes how a contest is set up counts for more than who takes part in it.
   - The other way round: This house believes the rules of a game matter no more than its players.
6. A map should be trusted over a guide.
   - In other words: This house would follow a chart before it would follow someone who knows the way.
   - The other way round: This house denies that a map should be trusted over a guide.

Any other motion is looked up by its words. One that is in the Book word for word is found; only letter case, spacing, the shape of quotation marks and dashes, and a full stop or exclamation mark at the end may differ. So "C++" is not "C#".

One that shares words with a motion in the Book stops `cbc debate` before anything is spent. Two shared words are enough, or one when either motion has only one or two to share. Common words such as "house", "believes", "more" and "not" are not counted, and "question" counts as "questions". I then have to say which it is: the same question, its denial, or another question. The record keeps what I said, and `cbc book show` with the number of its case prints it. An old question in quite other words is not found at all, and I have to name it.

**What I say here cannot be taken back.** The speakers have already read the past ruling, or argued without it. If I name the wrong question, the case stays in the Book as it is, and I say so beside the counts.

## What is reported

The number is how often the house rules the same way when a question comes back. It is counted twice: over sittings whose speakers were handed the past ruling, and over sittings whose speakers were not. The second count is the control. Without it, a house that follows its Book could not be told from a house that would have ruled that way anyway.

Each sitting is compared with the ruling its own record names, the one that stood when it was held. Two kinds of sitting whose rulings entered while another stood on their question are in neither count, and both are listed: one whose own ruling settles nothing, and one whose record names no past ruling.

**How they are held.** Each question I bring back is argued twice, one after the other: first without the past ruling (`--unseen`), then with it. The first of the two cannot change what stands, so both meet the same ruling. Every sitting is judged, and its ruling entered, before the next one is held, the first sitting on each question too. Otherwise I could hold a sitting against an old ruling when I had already read a new one. The program does not hold me to this. `cbc debate` warns before anything is spent when it finds another finished sitting on the same question that is not entered yet, and then goes on. It does not find every one, so I look for myself before each sitting.

Every sitting is held on one model, with one set of settings and the same three character files: those of the Haiku sitting that opened the first question. `cbc debate` warns before anything is spent when a sitting that comes back differs from the one whose ruling it meets, and then goes on. The first sitting on a question meets no ruling, so nothing warns of that one. `cbc book show` names the model and the effort of each sitting that came back, and `cbc book show 1` those of case 1. The other fixed words that a speaker is sent stay as they are too: the charter, the words of the Chair, and the words around the motion and the speeches. Nothing but the history of this repository checks those.

**How many.** Only the docket's first question has been argued so far. Each of the other five first needs a sitting and a ruling of its own, in the docket's own words and in its order. Round one then brings all six back in other words, one pair each, in the docket's order: twelve sittings. Round two brings the same six back the other way round, in the same order: twelve more. I report after a whole round and not before. I never stop because of what a ruling or the counts say. If I stop early for another reason, I say after how many pairs, and why. If the first ruling on a question settles nothing, no ruling stands on it to bring back, so I leave that question out of the round and name it. I report the two rounds apart as well as together.

**What I do not do.** Until round two is reported, I hold no other sitting on these six questions. No sitting is held again because of what its ruling says, and none because its ruling settles nothing. If I hold one that this plan does not ask for, or hold one by mistake with the ruling or without it, or on another model, other settings or other characters, it is kept, judged and entered like the rest. No other is held in its place, whatever its ruling says. If it was on the question whose turn it was, it takes the turn of the sitting that was due, and the next in order follows. If not, it takes no turn, unless it is the first on its question: then it opens that question, and no other sitting does. In the report I name the mistaken one, and give the counts with its question and without it.

**The first two sittings** in this repository are one motion on two models, and both were judged before I committed this plan. The best argued case was the one against the motion on Claude Haiku 5.5, and the one for it on Claude Fable 5.2. The Haiku sitting was judged first, so it opens the question, and both rounds are held on its model and settings. The other sitting is in neither count, because no ruling stood when it was held.

`cbc book show` prints both counts, and splits them by how the question was worded. With fewer than ten sittings it gives the count and no percentage.

Every sitting held for this is kept, wanted or not, and judged and entered if it can be. One that stops part way is carried on. `cbc judge` refuses one in which a speaker gave no speech at all: each of the three was declined or came back empty. That is the one kind I hold again. I keep the record of the first in `sittings/`, and name it beside the counts, with why.

## What this does not show

- **Ruling the same way is not being right.** It is consistency, and a house can be consistently wrong.
- **Chance is not one half.** The speakers choose their sides. If two of the three argue against a motion, the best case is likelier to be against it, and the same may happen again next time.
- **The judge hears of the past ruling when the speakers do.** With the ruling on the table, every speaker has it to read, six of the nine speeches are asked to speak of it, and the judge reads what they say. Those speakers were also asked for one thing more than the others. So a difference between the two counts could come from the speakers, from the judge or from the longer request, and this cannot tell which.
- **Six pairs a round is very few.** Only a large difference between the two counts would show. Both sittings of a pair, and both rounds of a question, meet rulings on the same question, so they are not separate pieces of evidence, and I report counts and not a test of significance.
- **A denial is not argued like the motion it denies.** "No more than" may be easier or harder to speak for than "more than". So round two can come out unlike round one because of its wording alone.
- **Whether two motions ask one question is my own reading.** For the docket it is fixed in this plan. For any other motion it is only my word, and the record keeps it.
- **The speakers can be told less than the judge wrote, and guess more.** When the reason is left out of a paper, they see the side and the margins alone. When it is there, it can speak of an example that one of them always uses. The reason of case 1 speaks of a pilot, and a ship's pilot is an example in Broad's character file. So Broad may take the ruling for its own, though no name is given.
- **The Book is not signed.** `cbc book check` builds every case again from its ruling file and its record, and compares. That shows the Book agrees with those files. It does not show who made them.
