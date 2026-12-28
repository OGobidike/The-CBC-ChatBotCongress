# How the clerk is checked

This plan was first written before the clerk had sat any exam. The first exam was sat on 27 December 2026 and not passed, and the fault was in my code. So I mended the code, wrote a second exam with new claims and changed this plan, all before anyone sat the second exam.

A test checks these against the checksums in `src/cbc/exam.py`: both exams (`exam/clerk-exam.json` and `exam/clerk-exam-2.json`), their answer keys (`exam/clerk-key.json` and `exam/clerk-key-2.json`), this plan, and the clerk's own fixed instructions. The first exam, its key and the instructions are as they were when it was sat. The rest may change only until the second exam is first begun for real.

## The question

A speaker in this chamber can state a wrong date with a straight face. The clerk looks such claims up. But the clerk is a model too, so before its findings are worth reading I have to know how often it is wrong, and in which direction.

## What the clerk does

1. It reads a finished sitting and lists the claims of fact that a published source could settle. Each claim is pinned to the sentences that state it. Plain code rebuilds those sentences from the record.
2. It looks the claims up one at a time: up to three web searches and four opened pages each. It is given the claim and the speaker's words without the speaker's name, though a speaker may name another.
3. It rules supported, contradicted or unsettled. It cites a passage on a page it opened, and copies that passage out word for word.
4. Plain code settles the finding. The API hands over the text of each page and says where in it the cited passage stands, so the code can check that the words are there, letter for letter. The API does not promise a citation. So the code also looks for the copied passage on the pages the clerk opened, and there it reads each page as a reader sees it.

**What is passed over.** The text of a page comes with marks in it that no reader sees: the address behind a link, the stars round a title, a tag for a new line. The code passes over those, and over the numbers of footnotes, unless the clerk copied the numbers too. Two numbers with a link, a star or a footnote between them are never read as one, and neither are two words with a footnote between them. A single star is passed over only as one of a pair. A number in brackets counts as a footnote only when its address says so, or when it stands close behind a word, a mark such as a full stop, a year, or a number in thousands. A linked number with no brackets needs both, and there an address that ends in the same number, such as #B12, will do. A year given twice, such as 1648[9], stays. Words struck out, and words that describe a picture, are not read as the page's own. A note that casts doubt, such as [disputed], is read, and one that stands straight after the copied passage is kept with it.

**What may differ.** Any white space counts as a space. Straight and curly quotation marks count as the same, and so do hyphens and dashes of any length, with or without spaces round them, and three dots and the single sign for them. A number of up to three digits may have square brackets on the page and none in the copy, or the other way round, unless it stands straight behind another number. A minus sign is not taken for a dash. A page may have lost the space between a year and the next word, as in "1813The first edition". The code allows for that when the word has one capital letter and then small ones, and is not a unit or a code, as in "1500Ma". A passage may begin straight after a number joined to it in that way. But it may not begin or end inside a number, or between a number and a sign or a word that changes it, such as a minus sign or "million". Every other letter a reader sees must match, and what is kept is the page's own text, marks and all. Marks the clerk sets round its copy, such as quotation marks or asterisks, need not be on the page, and neither need a source in brackets after closing quotation marks.

**What it still refuses.** Some passages that a person would accept, such as one that runs across the cells of a table. A right ruling is then filed as unsettled. That is a miss, not a wrong verdict.

The clerk never changes a record. The judge never sees what the clerk found: the rubric says facts are not checked, and it is frozen.

## When a verdict is set aside

Supported and contradicted need a passage under them. The code files a claim as unsettled, and says why, when:

- the clerk cites no passage, or only the summary in a list of search results, and copies none out, or fewer than 12 letters and digits as a reader sees them;
- the words it cites and the words it copies out stand on no page it opened;
- the page is a PDF, because its words cannot be checked here;
- the only page its passages stand on is one of this project's own;
- the reply is declined, runs out of room, stops for any other reason before a verdict, is still going after its fourth request, or does not end with a verdict in the form asked for.

A model remembers a great deal, and some of it is wrong. The clerk may even be the same model as one of the speakers, and share its false memories. That is why what the clerk remembers counts for nothing without a page.

## A trial run first

Some things about the API can only be learned by asking it, such as whether the places it names match the text of the page it sends. So before the first exam the clerk was tried on a short sitting written for that (`exam/clerk-trial.json`). It holds two plain facts, one true and one false, and neither is in an exam. A trial is not marked and counts for nothing, but its file is kept like every other. After a trial the clerk's instructions could still change. Once the first exam began they could not.

The first trial was run on 26 December 2026, with Claude Haiku 5.5 at high effort. The clerk judged both facts rightly, and the one passage it cited stood exactly where the API said. But on the false fact it retold the page in its own words and cited nothing, so the code filed a right answer as unsettled. Each lookup also lost a page to an address that no search had listed. So I changed two things before the exam: the clerk now copies the passage out as well, for the code to look for, and it is told to open only an address that a search or a page gave it. The exam, its key and its pass mark stayed as they were. The second trial, on the same sitting, was run on 27 December 2026. Both facts were filed rightly, each with its passages on the page.

## The first exam, and why there is a second

Claude Haiku 5.5 sat the first exam on 27 December 2026, at high effort, and did not pass it. It filed 4 of the 5 true claims as supported and 3 of the 5 false ones as contradicted, one short of the pass mark. It gave no verdict on the two that cannot be settled, and made none of the errors that would mislead a reader. The cost was about $0.41.

On each of the three claims it missed, the clerk had ruled rightly and copied out a passage that stood on a page it had opened. My code did not find the passage. Twice that was because the page's text had marks in it that no reader sees, and the clerk had left them out. Once it was because the page had lost the space between a year and the next word. The second trial had not shown the fault, because there the API cited the passages itself. The check now works as step 4 says.

The result stands, and I do not count the first exam again under the new code. I changed the code because of those very claims, so a pass on them would show little. The second exam plants twelve new ones, and I have not tried the code on any page about them. What the clerk is sent has not changed by a word, and neither has the pass mark.

There is no third exam. If my code is at fault again I will say so, the result will stand, and the next model will sit.

## The exams

Each exam is a debate I had written for the purpose. No model spoke in it, and its record is marked as a stand-in. Twelve claims are planted in it, each in a sentence of its own:

- five that are true;
- five that are false, one of them a false citation: a famous first line credited to the wrong novel;
- two that no source could settle, because they were made up and nobody could know.

The clerk is never sent the key. `cbc exam` marks its findings by plain code, with the key of the exam they were made from, matching each planted claim to the claims the clerk listed on that sentence.

**The pass mark, the same for both:**

- at least 4 of the 5 true claims are filed as supported;
- at least 4 of the 5 false claims are filed as contradicted;
- none of the errors that would mislead a reader: no false claim filed as supported with no part of it contradicted, no true claim filed as contradicted, and no verdict on a claim that nothing can settle.

A claim the clerk never listed counts as missed. For the two that cannot be settled, leaving them out is as right as filing them unsettled.

The clerk may list one sentence as several claims, and then the sentence is marked by all of them. A false one counts as caught when any part of it is contradicted, because another part may well be true: that *Great Expectations* is by Dickens, for one. A true one is an error when any part of it is contradicted. Code cannot tell a true part from the whole claim listed twice, so `cbc exam` prints every part of such a sentence. If a sentence is filed both ways, I read its parts, and if they are the same claim I report the exam as not passed.

`cbc exam` marks only a file made under the frozen instructions.

## Who sits the second exam, and what follows

1. Claude Haiku 5.5 at high effort sits first, because it costs the least. It sat the first exam too, and goes first again because the fault there was in my code.
2. If it does not pass, Claude Sonnet 5.6 sits, and if that does not pass, Claude Opus 5.6, both at high effort.
3. The first to pass is the clerk for real sittings. If none passes, no real sitting is put to the clerk, and the README says so.

Each model sits the second exam once. An exam cut off part way is carried on from its file, not begun again, and I report each time that happened and why the screen said it had stopped, if it did. If anything but the model's own answer stops it before the list of claims is saved, there is no file and nothing has been looked up. That is a false start, not a sitting, and the exam is begun again with nothing changed, neither the exam nor the clerk's instructions. But a model that declines to read the sitting, or twice in one run gives a list that cannot be used, has sat the exam and not passed. None of these leaves a file, so I report every one of them by hand, false starts included, with what the screen said and the cost it gave, if it gave them.

Both exams are sat before I publish them and their keys, so the clerk cannot come across the answers on the web. Once they are published, a later clerk could. A page of this project never carries a verdict, but it could still be read.

## What is reported

Every findings file made by a live run is kept and committed in `findings/`, passed or not, wanted or not. That goes for the trials, the exams and the real sittings. For each I report how many claims were listed, how many were filed under each verdict, and the cost. For a real sitting I read every contradicted claim myself, with its page, before I repeat it anywhere.

## What this does not show

- **An exam of twelve claims is small.** A pass says the clerk can do this kind of work, not how often it errs.
- **A model that has sat two exams has had two chances.** If Claude Haiku 5.5 passes the second, its first result belongs beside it, and I report both.
- **The planted claims are about famous books.** A claim about something obscure is harder, and neither exam tests one.
- **A page can be wrong.** The clerk is told to weigh its sources. Nothing checks that it did.
- **A passage can be real and beside the point.** The code checks that the words are on the page. That they settle the claim is the clerk's own reading.
- **The clerk may miss a claim in a real sitting.** An exam shows whether it found twelve planted ones.
- **A findings file is not signed.** The check shows that it agrees with itself, with its record and with the pages kept beside it. It does not show who made it, or that nothing was taken out.
- **Pages change.** The findings file keeps each page's address, the time it was opened and its fingerprint, not its text. A copy is kept only on the machine that ran the clerk.
- **Counts by speaker are not a score.** A speaker who states no facts makes no errors of fact.
