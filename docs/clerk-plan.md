# How the clerk is checked

This plan was written before the clerk first sat its exam, together with the exam (`exam/clerk-exam.json`), the answer key (`exam/clerk-key.json`) and the clerk's own fixed instructions. A test checks all four against the checksums in `src/cbc/exam.py`. They may change only until the exam is first begun for real. After that, a change makes a new exam, and everything already sat is reported beside it.

## The question

A speaker in this chamber can state a wrong date with a straight face. The clerk looks such claims up. But the clerk is a model too, so before its findings are worth reading I have to know how often it is wrong, and in which direction.

## What the clerk does

1. It reads a finished sitting and lists the claims of fact that a published source could settle. Each claim is pinned to the sentences that state it. Plain code rebuilds those sentences from the record.
2. It looks the claims up one at a time: up to three web searches and four opened pages each. It is given the claim and the speaker's words without the speaker's name, though a speaker may name another.
3. It rules supported, contradicted or unsettled. It cites a passage on a page it opened, and copies that passage out word for word.
4. Plain code settles the finding. The API hands over the text of each page and says where in it the cited passage stands, so the code can check that the words are there, letter for letter. The API does not promise a citation. So the code also looks for the copied passage on the pages the clerk opened. Any white space counts as a space, straight and curly quotation marks count as the same, and so do hyphens and dashes of any length. Every other character must match, and what is kept is the page's own words. Marks the clerk sets round its copy, such as quotation marks or asterisks, need not be on the page, and neither need a source in brackets after closing quotation marks.

The clerk never changes a record. The judge never sees what the clerk found: the rubric says facts are not checked, and it is frozen.

## When a verdict is set aside

Supported and contradicted need a passage under them. The code files a claim as unsettled, and says why, when:

- the clerk cites no passage, or only the summary in a list of search results, and copies none out, or fewer than 12 letters and digits;
- the words it cites and the words it copies out stand on no page it opened;
- the page is a PDF, because its words cannot be checked here;
- the only page its passages stand on is one of this project's own;
- the reply is declined, runs out of room, stops for any other reason before a verdict, is still going after its fourth request, or does not end with a verdict in the form asked for.

A model remembers a great deal, and some of it is wrong. The clerk may even be the same model as one of the speakers, and share its false memories. That is why what the clerk remembers counts for nothing without a page.

## A trial run first

Some things about the API can only be learned by asking it, such as whether the places it names match the text of the page it sends. So before the exam the clerk is tried on a short sitting written for that (`exam/clerk-trial.json`). It holds two plain facts, one true and one false, and neither is in the exam. The trial is not marked and counts for nothing, but its file is kept like every other. After it the clerk's instructions may still change. Once the exam begins they may not.

The first trial was run on 26 December 2026, with Claude Haiku 5.5 at high effort. The clerk judged both facts rightly, and the one passage it cited stood exactly where the API said. But on the false fact it retold the page in its own words and cited nothing, so the code filed a right answer as unsettled. Each lookup also lost a page to an address that no search had listed. So I changed two things before the exam: the clerk now copies the passage out as well, for the code to look for, and it is told to open only an address that a search or a page gave it. The exam, its key and its pass mark are as they were. A second trial on the same sitting comes before the exam, and both trials are reported.

## The exam

The exam is a debate I had written for the purpose. No model spoke in it, and its record is marked as a stand-in. Twelve claims are planted in it, each in a sentence of its own:

- five that are true;
- five that are false, one of them a false citation: a famous first line credited to the wrong novel;
- two that no source could settle, because they were made up and nobody could know.

The clerk is never sent the key. `cbc exam` marks its findings by plain code, matching each planted claim to the claims the clerk listed on that sentence.

**The pass mark:**

- at least 4 of the 5 true claims are filed as supported;
- at least 4 of the 5 false claims are filed as contradicted;
- none of the errors that would mislead a reader: no false claim filed as supported with no part of it contradicted, no true claim filed as contradicted, and no verdict on a claim that nothing can settle.

A claim the clerk never listed counts as missed. For the two that cannot be settled, leaving them out is as right as filing them unsettled.

The clerk may list one sentence as several claims, and then the sentence is marked by all of them. A false one counts as caught when any part of it is contradicted, because another part may well be true: that *Great Expectations* is by Dickens, for one. A true one is an error when any part of it is contradicted. Code cannot tell a true part from the whole claim listed twice, so `cbc exam` prints every part of such a sentence. If a sentence is filed both ways, I read its parts, and if they are the same claim I report the exam as not passed.

`cbc exam` marks only a file made under the frozen instructions.

## Who sits it, and what follows

1. Claude Haiku 5.5 at high effort sits first, because it costs the least.
2. If it does not pass, Claude Sonnet 5.6 sits, and if that does not pass, Claude Opus 5.6, both at high effort.
3. The first to pass is the clerk for real sittings. If none passes, no real sitting is put to the clerk, and the README says so.

Each model sits the exam once. An exam cut off part way is carried on from its file, not begun again, and I report each time that happened and why the screen said it had stopped, if it did. If anything but the model's own answer stops it before the list of claims is saved, there is no file and nothing has been looked up. That is a false start, not a sitting, and the exam is begun again with nothing changed, neither the exam nor the clerk's instructions. But a model that declines to read the sitting, or twice in one run gives a list that cannot be used, has sat the exam and not passed. None of these leaves a file, so I report every one of them by hand, false starts included, with what the screen said and the cost it gave, if it gave them.

The exam is sat before I publish it and its key, so the clerk cannot come across the answers on the web. Once they are published, a later clerk could. A page of this project never carries a verdict, but it could still be read.

## What is reported

Every findings file made by a live run is kept and committed in `findings/`, passed or not, wanted or not. That goes for the trials, the exams and the real sittings. For each I report how many claims were listed, how many were filed under each verdict, and the cost. For a real sitting I read every contradicted claim myself, with its page, before I repeat it anywhere.

## What this does not show

- **One exam of twelve claims is small.** A pass says the clerk can do this kind of work, not how often it errs.
- **The planted claims are about famous books.** A claim about something obscure is harder, and the exam does not test one.
- **A page can be wrong.** The clerk is told to weigh its sources. Nothing checks that it did.
- **A passage can be real and beside the point.** The code checks that the words are on the page. That they settle the claim is the clerk's own reading.
- **The clerk may miss a claim in a real sitting.** The exam shows whether it found twelve planted ones.
- **A findings file is not signed.** The check shows that it agrees with itself, with its record and with the pages kept beside it. It does not show who made it, or that nothing was taken out.
- **Pages change.** The findings file keeps each page's address, the time it was opened and its fingerprint, not its text. A copy is kept only on the machine that ran the clerk.
- **Counts by speaker are not a score.** A speaker who states no facts makes no errors of fact.
