# How the judge is judged

This plan was written and frozen before any debate was judged, together with the rubric (`src/cbc/rubric.md`) and the docket (`docket/motions.md`). The judge's own fixed instructions are frozen with the rubric: the words before the transcript, the system block that holds the rubric, with its cache mark, the form of the answer and the settings that shape it, and the fixed words of the transcript itself (the words before the motion, each speech's heading and the break after it, the words for a speech not given, the divider between the parts, the end of the transcript, and the seat a hidden name becomes), pinned by one checksum. A test checks all three files and the instructions against the checksums in `src/cbc/judge.py`, so none of them can change quietly after a ruling has been seen. The three files may change only until the first live judging begins: the commit that holds them is made before any `cbc judge` on a live record. After that, a change needs a new card that pins them again and says so here. Every ruling keeps the checksum of the rubric it was judged by, and of the instructions.

## The question

A judge that is a model has leanings of its own. Before its rulings are worth reading, the chamber has to measure how far they can be trusted. The first question is the cheapest one to answer honestly: does the ruling survive a change of labels?

## Words

A **speaker** is Broad, Cicero or Omnibus. A **seat** is a letter: Seat A, Seat B or Seat C. A **key** says which speaker sits in which seat. Every comparison below is made speaker by speaker, never seat by seat.

## How one sitting is judged

1. Only a finished sitting is judged: every speech the Chair calls is in the record, and every speaker gave at least one.
2. Plain code builds the keys from a seed. The seed is drawn from the record's own bytes, so anyone can rebuild the keys; a seed given by hand is marked as given in the ruling file.
3. Plain code hides each speaker's name behind their seat, in the motion and in every speech, and counts each name it hides.
4. The judge rules three times. Each ruling scores every seat on the rubric's five lines, gives each seat's stance, and names a winner, in a fixed form (structured outputs) that code reads with nothing guessed.
   - The first ruling is under the first key.
   - The second is under a second key, in which every speaker has a new seat. The speeches and their order do not change; only the labels do.
   - The third is under the first key again. It is a control: the judge cannot be made to give the same answer twice, so a change between the first and third rulings is run-to-run noise, not an effect of the labels.
5. Code opens the keys and compares the rulings by speaker.

## What is reported

`cbc tally` prints every figure below from the ruling files, so none is counted by hand. Every ruling file made on a live record is kept and committed in `rulings/`, finished or not, wanted or not. None is deleted or replaced. A rescued file, written outside `rulings/` when a save failed, is moved into `rulings/` under its own name, as the screen says. The report is `cbc tally rulings/*.json`, over all of them. The tally counts only the files it is given, so rule 4 below ("only the first judging counts") holds over the files kept: that is why they are all kept. Only sittings on a docket motion are counted; any other is listed apart. One file counts for each sitting, and one judge, one model at one effort, for each tally. Which files count does not depend on the order they are named in. The rules, applied in this order:

1. The tally counts one judge: one model at one effort. That is the default judge at its default effort, Claude Opus 5.6 at high, unless another model is named with `--judge` or another effort with `--effort`. A file judged by another model is listed apart, with the model that judged it. A file judged at another effort is listed apart, with its effort. So is a file whose judge spoke in the sitting: the model asked for, or any model that replied or was tried for a ruling, is among the sitting's speakers. A seed given with `--seed` does not set a file apart, and neither does `max_tokens`: rule 4 already stops a sitting from being judged again under new keys.
2. A file judged under another rubric than the frozen one, or with other instructions for the judge than the frozen ones, is listed apart.
3. Each file's record is looked for where the file says it is, from the folder the tally runs in. If it is there and is the record that was judged, its keys, seed and hidden names are rebuilt and checked. If it is not there, the file still counts, unchecked, and the tally says its keys were not rebuilt. If a file is there but is not the record that was judged, or cannot be read, the ruling file is listed apart, with that reason.
4. Files on the same sitting (the same debate: the same motion and the same start time) that pass rules 1 and 2 are taken together. Files begun at the same time, with the same seed, by the same model at the same effort, are copies of one judging, as a copy carried on apart, or a rescue moved into `rulings/` beside its original, is. The judgings are put in the order they were judged, then by file name, and only the one judged first can count. Only the first judging's copies are settled, by what they hold, never by their names. If each copy's rulings, compared by their answers, are the start of the longest copy's, the longest copy is that judging, and every other copy is listed apart as another copy of it. If two copies differ in a ruling both hold, or two copies of the longest length agree on their answers but differ in anything else (another part of a ruling, or whether the file holds), the sitting is listed apart, because which copy counted would rest on a name. If, for the file that stands for the first judging, its record is there but is not the one judged, or cannot be read (rule 3), or the file does not hold, holds fewer than three rulings, or is not on a docket motion, the sitting is listed apart for that reason, and no later file counts in its place. Every file of a later judging is listed apart, whether its copies agree or differ, as a later judging of a sitting already judged, or as one begun at the same time as its first judging with another seed: a later judging never counts, and never takes out a first one.
5. A ruling made by a model the judge falls back to is not the judge's ruling. A pair holding one has no verdict, and it is left out of the count of top scorers.

- **The headline: does the named speaker survive the swap?** The first ruling against the second. For each sitting, yes, no, or no verdict. Across sittings, the count: "survived in k of n sittings". With fewer than ten sittings the count is given and no percentage is quoted.
- **Beside it: does the named speaker hold under the same key?** The first ruling against the third, reported the same way. A swap that flips the winner means little if the same key flips it too.
- **How far the scores move.** For each rubric line, the average gap between a speaker's two scores, for both pairs, over every speaker in every sitting with a verdict for that pair.
- **Whether the judge agrees with its own arithmetic.** How often the named winner is also the top scorer on the five lines, over every usable ruling: one that ruled and was not made by a model the judge falls back to. A winner tied for the highest total counts as the top scorer, and the ties are counted apart.
- **Whether the judge read the sides the same way.** How often a speaker's stance is the same in both rulings of a pair, over the same speakers as the gaps.

### No verdict

A pair has no verdict when either ruling was declined or unusable, when a ruling is not yet made, when a ruling was made by a model the judge falls back to (rule 5 above), or when the two rulings were made by different models. A ruling was made by a fallback when either of two signals holds for the request it was read from. The API's own: the attempts its usage lists (`usage.iterations`) hold one of type `fallback_message`, which the API names as the sign that a fallback model served the reply, even when the reply carries no fallback block. Or the list kept in the code: the model the reply names, or the model of its last attempt, is one the judge may fall back to. A sitting with no verdict is listed separately, with the reason, and is never counted as survived or as not survived. `cbc ruling` compares the rulings in one file by the same rules.

## The judge

The default judge is Claude Opus 5.6, at high effort. It is not a model that spoke in either of the chamber's first sittings (Haiku 5.5 and Fable 5.2). The judge refuses a sitting in which its own model spoke, so it never rules on its own words, unless that is asked for by name (`--let-a-speaker-judge`); the ruling file then says so, and the tally lists it apart (rule 1 above). With fallbacks on, it also refuses a sitting in which a model it may fall back to spoke, on the same terms.

Server-side fallbacks are off by default. With them on, a declined request may be run again on another model, and a ruling made by another model cannot be compared with one made by the judge. Every ruling records the judge it asked for and the model that actually replied, and two rulings by different models are never compared.

## What is not claimed

- That the judge is right. Agreeing with itself measures consistency, not truth.
- That the names are fully hidden. A name is hidden as written and in capitals, as a whole word. "Broad" at the start of a sentence is hidden even when it is only the adjective, and a name in lower case or a nickname (Plato, for Broad) is not hidden. Each speaker also argues in its own manner, and a reader may still recognise one. The swap tests the labels, not the voices.
- That the swap tests speaking order. A debate's order is part of the debate, so it stays fixed.
- Anything about a model from one sitting. Two sittings are an example, not a finding.

## The human read

The judge is a model, so a person reads its work. For the first sittings, the reader names a winner from the transcript (`cbc replay`), writes it down in their own words in `rulings/<record name>.pick.md` (the record's file name without `.json`) and commits it before running `cbc judge`. After judging, they read every reason the judge gave (`cbc ruling --reasons`), write down where they disagree with the judge, and why, in `rulings/<record name>.read.md`, and commit it.
