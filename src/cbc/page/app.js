// The page's own script: it opens a debate from the records, tells it line by line, leads each
// pointer back to its source, and lets the visitor judge before the judge's ruling is shown.
import { chamber, HALL, STAGE } from "./chamber.js";
import { difference, exact } from "./check.js";

const $ = (id) => document.getElementById(id);
const esc = (text) => String(text).replace(/[&<>"']/g, (mark) => `&#${mark.charCodeAt(0)};`);
const SPEAKERS = ["Broad", "Cicero", "Omnibus"];
const SCHOOLS = { Broad: "the questioner", Cicero: "the advocate", Omnibus: "the storyteller" };
const LINES = ["Met the other side", "Reasoning", "Evidence", "Fairness", "Clarity"];
const STATES = {
  declined: "Claude declined this speech. The record holds no words for it, and the speakers after it were not shown it.",
  empty: "This reply ended with no speech in it, and the speakers after it were not shown it.",
};
const PHONE = matchMedia("(max-width: 860px)");

let debate = null; // the debate that is open
let number = 1; // the speech on show, counted from 1
let quote = null; // the gold words that are open, counted from 0
let line = -1; // the sentence being told, or -1 when none is
let telling = null; // "play", "listen" or null
let turn = 0; // goes up whenever the telling stops, so that a late step knows it is late
let timer = 0;
let finished = false;
let vote = null;
let sheet = 0;
let cell = null;

const speech = () => debate.speeches[number - 1];
const sentences = (said) => {
  const found = [];
  for (const [text, at] of said.pieces) if (at >= 0) found[at] = (found[at] ?? "") + text;
  return found.map((text) => text.replace(/\s+/g, " ").trim());
};
const paper = (named) =>
  named === 0
    ? debate.motion_sentences
    : named === "ruling"
      ? debate.past
      : sentences(debate.speeches[named - 1]);
const titled = (named) => {
  if (named === 0) return "The motion";
  if (named === "ruling") return "The house’s past ruling";
  const { who, round } = debate.speeches[named - 1];
  return `${esc(who)}, ${esc(round)}`;
};
// The speech a quote leads to. Words that were not found lead nowhere, so no line is drawn for them.
const leads = ({ paper: named, check }) => typeof named === "number" && named > 0 && check !== "unresolved";
const pointed = (said, which) => {
  const [place] = said.quotes[which];
  return leads(place) ? debate.speeches[place.paper - 1].who : null;
};
const times = (count) => (count === 1 ? "once" : count === 2 ? "twice" : `${count} times`);

// --- The opening --------------------------------------------------------------------------------

const hall = chamber($("hall"), HALL);
const [first] = $("try").hash.slice(1).split("--");
$("try").addEventListener("click", (event) => {
  if (event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  $("source").hidden = false;
  $("try").classList.add("on");
  hall("Omnibus", "Cicero");
});

// --- The chamber --------------------------------------------------------------------------------

const light = chamber($("stage"), STAGE);

const address = (which = quote) =>
  debate.id + (number > 1 || which !== null ? `--${number}` : "") + (which === null ? "" : `--${which + 1}`);

const drawSpeech = () => {
  const said = speech();
  $("who").className = `who ${said.who}`;
  $("who").innerHTML = `${esc(said.who)} <span>${SCHOOLS[said.who]}, ${esc(said.round)}</span>`;
  $("before").innerHTML = said.note
    ? `<p class="note">${esc(said.note.text)} <a href="${esc(said.note.link)}">${esc(said.note.says)}</a></p>`
    : "";
  const piece = ([text, at]) => `<span data-line="${at}">${esc(text)}</span>`;
  let html = said.state === "delivered" ? "" : `<span class="state">${STATES[said.state]}</span>`;
  for (let i = 0; i < said.pieces.length; i++) {
    const which = said.pieces[i][2];
    if (which < 0) {
      html += piece(said.pieces[i]);
      continue;
    }
    const run = [said.pieces[i]]; // one quote may run over several sentences
    while (said.pieces[i + 1]?.[2] === which) run.push(said.pieces[++i]);
    const [text, at] = run.pop();
    const end = text.trimEnd();
    const inside = [...run, [end, at]].map(piece).join("");
    html += `<a class="quote" data-quote="${which}" href="#${debate.id}--${number}--${which + 1}">${inside}</a>${text.slice(end.length)}`;
  }
  $("speech").innerHTML = html;
  const last = number === debate.speeches.length && debate.judge.length > 0;
  $("after").innerHTML = last ? '<p class="row"><a class="btn" href="#judge">Now you judge</a></p>' : "";
};

const drawSide = () => {
  const side = $("side");
  side.classList.toggle("open", quote !== null);
  side.setAttribute("aria-live", telling ? "off" : "polite");
  if (quote === null) {
    const count = speech().quotes.flat().length;
    side.innerHTML = `<h3>Where the words come from</h3><p>${
      count
        ? `This speech points ${times(count)} at something said before. Touch the gold words to see the exact sentence.`
        : "This speech points at nothing said before."
    }</p>`;
    return;
  }
  const places = speech().quotes[quote];
  side.innerHTML =
    places.map(shownPlace).join("") +
    `<div class="row">${
      leads(places[0])
        ? '<button class="btn quiet" type="button" data-do="read">Read that speech</button>'
        : ""
    }<button class="btn quiet" type="button" data-do="copy">Copy a link to this</button><button class="btn quiet" type="button" data-do="close">Close</button></div>`;
};

const shownPlace = (place, at) => {
  const { paper: named, first: from, last: to, check, words, own } = place;
  if (check === "unresolved") {
    return `<h3>Not found</h3><p class="around">“${esc(words)}”</p><p class="no">The program could not find these words where the speaker pointed, so nothing here vouches for them.</p>`;
  }
  const there = paper(named);
  const held = there.slice(from, to).join(" ");
  const stand = to - from > 1 ? `sentences ${from + 1} to ${to}` : `sentence ${from + 1}`;
  const who = typeof named === "number" && named > 0 ? debate.speeches[named - 1].who : "";
  const around = `<h3 class="${who}">${titled(named)}</h3><p class="around">${from ? `${esc(there[from - 1])} ` : ""}<mark>${esc(held)}</mark>${there[to] ? ` ${esc(there[to])}` : ""}</p>`;
  if (check !== "exact") {
    return `${around}<p class="partly">Found, but not exactly where the speaker pointed. The words stand in ${stand}.</p>`;
  }
  const theirs = own ? "<p>The gold words in the speech are the speaker’s own. They point at this sentence.</p>" : "";
  if (debate.hosted) {
    return `${around}<p class="ok">Exact. The speaker wrote down this place and the first words of sentence ${from + 1}, and they match.</p>${theirs}`;
  }
  const tried = at
    ? ""
    : `<details><summary>Try to fool the check</summary><p>Change a word, as if the quote had been bent a little.</p><textarea aria-label="The quoted words">${esc(held)}</textarea><p class="ok" role="status">Exact.</p><p class="difference"></p></details>`;
  return `${around}<p class="ok">Exact. These words stand in ${stand}.</p>${theirs}${tried}`;
};

const mark = () => {
  for (const piece of $("speech").querySelectorAll("[data-line]")) {
    piece.classList.toggle("now", line >= 0 && Number(piece.dataset.line) === line);
  }
  for (const link of $("speech").querySelectorAll(".quote")) {
    link.classList.toggle("on", Number(link.dataset.quote) === quote);
  }
};

// Draw what has changed. `whole` is for another speech, or another debate.
const draw = (whole) => {
  const said = speech();
  if (whole) drawSpeech();
  mark();
  drawSide();
  drawMap();
  const untouched = number === 1 && line < 0 && quote === null;
  light(untouched ? null : said.who, quote === null ? null : pointed(said, quote));
  $("where").textContent = `Speech ${number} of ${debate.speeches.length}`;
  $("back").disabled = number === 1;
  $("next").disabled = number === debate.speeches.length;
  $("play").textContent = telling === "play" ? "Pause" : "Play";
  $("listen").textContent = telling === "listen" ? "Pause" : "Listen";
  $("watch").classList.toggle("telling", telling !== null);
};
const keep = () => history.replaceState(null, "", `#${address()}`);

// Bring a line out from under the chamber or the sheet.
const bring = (piece, behavior = "auto") => {
  if (!piece) return;
  const box = piece.getBoundingClientRect();
  const top = 70 + (telling ? $("show").offsetHeight : 0);
  const sheetHigh = PHONE.matches && quote !== null ? $("side").offsetHeight + 8 : 80;
  let by = box.top < top || box.bottom > innerHeight - sheetHigh ? box.top - top - 24 : 0;
  if (quote !== null && !telling && !PHONE.matches) {
    // Near the end of a speech the panel beside it cannot come down as far as the line does. So the
    // page stops where the panel's first words are in sight, as long as the line still is.
    const beside = $("side").parentElement.getBoundingClientRect().bottom - $("side").offsetHeight;
    if (beside - by < top) by = Math.max(beside - top - 24, box.bottom - innerHeight + 24);
  }
  if (by) scrollBy({ top: by, behavior });
};

const go = (to, which = null) => {
  stop();
  const whole = to !== number;
  number = to;
  quote = which;
  line = -1;
  finished = false;
  draw(whole);
  keep();
};

$("speech").addEventListener("click", (event) => {
  const link = event.target.closest(".quote");
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  go(number, Number(link.dataset.quote));
  bring(link);
});
const close = () => {
  const link = $("speech").querySelector(".quote.on");
  go(number);
  link?.focus({ preventScroll: true });
};
$("side").addEventListener("click", async (event) => {
  const wish = event.target.closest("[data-do]");
  if (!wish) return;
  if (wish.dataset.do === "close") close();
  if (wish.dataset.do === "read") {
    go(speech().quotes[quote][0].paper);
    $("who").focus({ preventScroll: true });
    $("who").scrollIntoView({ block: "center" });
  }
  if (wish.dataset.do === "copy") {
    const link = `${location.href.split("#")[0]}#${address()}`;
    try {
      await navigator.clipboard.writeText(link);
      wish.textContent = "Copied";
    } catch {
      wish.textContent = link;
    }
  }
});
addEventListener("keydown", (event) => {
  if (event.key === "Escape" && debate && quote !== null) close();
});
$("side").addEventListener("input", (event) => {
  const { paper: named, first: from, last: to } = speech().quotes[quote][0];
  const held = paper(named).slice(from, to).join(" ");
  const same = exact(event.target.value, held);
  const [verdict, parts] = event.target.parentElement.querySelectorAll("[role=status], .difference");
  verdict.className = same ? "ok" : "no";
  verdict.textContent = same ? "Exact." : "Not exact. This is not what was said there.";
  const tags = { added: "del", missing: "ins" };
  parts.innerHTML = same
    ? ""
    : difference(event.target.value, held)
        .map(([kind, word]) => (kind === "same" ? esc(word) : `<${tags[kind]}>${esc(word)}</${tags[kind]}>`))
        .join(" ");
});

// --- Telling the debate -------------------------------------------------------------------------

const stop = () => {
  clearTimeout(timer);
  turn += 1;
  telling = null;
  window.speechSynthesis?.cancel();
};

const tell = () => {
  const said = speech();
  const text = sentences(said)[line] ?? "";
  const hit = said.pieces.find(([, at, which]) => at === line && which >= 0);
  quote = hit ? hit[2] : null;
  draw(line === 0);
  bring($("speech").querySelector(".now") ?? $("speech"));
  const mine = turn;
  const next = () => mine === turn && step();
  if (telling === "listen" && text) {
    const words = new SpeechSynthesisUtterance(text);
    const voices = speechSynthesis.getVoices().filter((voice) => voice.lang.startsWith("en"));
    const seat = SPEAKERS.indexOf(said.who);
    if (voices.length) words.voice = voices[seat % voices.length];
    words.pitch = [0.75, 1, 1.35][seat];
    words.onend = next;
    words.onerror = () => mine === turn && pause();
    speechSynthesis.speak(words);
  } else {
    timer = setTimeout(next, 1000 + text.split(" ").length * 270 + (hit ? 900 : 0));
  }
};

const step = () => {
  line += 1;
  if (line >= Math.max(1, sentences(speech()).length)) {
    if (number === debate.speeches.length) {
      pause();
      line = -1;
      quote = null;
      finished = true;
      draw(false);
      bring($("after").firstElementChild);
      return;
    }
    number += 1;
    line = 0;
  }
  tell();
};

const pause = () => {
  stop();
  draw(false);
  keep();
};

// Play goes on from the sentence where it was paused.
const start = async (how) => {
  if (!debate) await route(); // the first one never arrived
  if (!debate) return;
  lost("");
  if (telling === how) return pause();
  stop();
  telling = how;
  if (finished) {
    finished = false;
    number = 1;
    line = -1;
  }
  if (line < 0) step();
  else tell();
};
$("play").addEventListener("click", () => start("play"));
$("listen").addEventListener("click", () => start("listen"));
$("back").addEventListener("click", () => go(number - 1));
$("next").addEventListener("click", () => go(number + 1));
$("begin").addEventListener("click", async (event) => {
  event.preventDefault();
  const landed = debate?.id === first || (await open(first));
  if (landed && !telling) start("play");
  if (landed !== null) $(landed ? "show" : "watch").scrollIntoView();
});
const voices = () => {
  $("listen").hidden = !window.speechSynthesis?.getVoices().length;
};
voices();
window.speechSynthesis?.addEventListener?.("voiceschanged", voices);

// --- The map: the whole debate as one line ------------------------------------------------------

const drawMap = () => {
  const map = $("map");
  const wide = map.clientWidth;
  if (!debate || wide < 200) return; // not laid out yet: the observer calls again
  const small = wide < 600;
  const high = small ? 128 : 168;
  const gap = small ? 4 : 8;
  const ground = high - 34;
  const lengths = debate.speeches.map((said) => Math.max(60, said.pieces.reduce((sum, [text]) => sum + text.length, 0)));
  const scale = (wide - gap * (lengths.length - 1)) / lengths.reduce((sum, length) => sum + length, 0);
  const starts = lengths.map((_, i) => lengths.slice(0, i).reduce((sum, length) => sum + length * scale + gap, 0));
  const middle = (i, wanted) => {
    let at = 0;
    let from = -1;
    let to = 0;
    for (const piece of debate.speeches[i].pieces) {
      if (wanted(piece)) {
        if (from < 0) from = at;
        to = at + piece[0].length;
      }
      at += piece[0].length;
    }
    return starts[i] + ((from + to) / 2) * scale;
  };
  let arcs = "";
  let over = "";
  debate.speeches.forEach((said, i) =>
    said.quotes.forEach((places, which) =>
      places.forEach((place) => {
        if (!leads(place)) return;
        const from = middle(i, (piece) => piece[2] === which);
        const to = middle(place.paper - 1, (piece) => piece[1] === place.first);
        const mine = i + 1 === number;
        const on = mine && which === quote;
        const rise = Math.min(ground - 8, 16 + Math.abs(from - to) * 0.34) * 1.3;
        const look = on ? "on" : `${said.who}${mine && quote === null ? " mine" : ""}`;
        const path = `<path class="${look}" data-speech="${i + 1}" data-quote="${which}" d="M${from} ${ground}C${from} ${ground - rise} ${to} ${ground - rise} ${to} ${ground}"/>`;
        if (on) over += path;
        else arcs += path;
      }),
    ),
  );
  const bars = debate.speeches
    .map((said, i) => {
      const mine = i + 1 === number;
      const width = lengths[i] * scale;
      return `<g data-speech="${i + 1}"><rect class="touch" x="${starts[i]}" y="${ground - 2}" width="${width}" height="36"/><rect class="${said.who}${mine ? " mine" : ""}" x="${starts[i]}" y="${ground}" width="${width}" height="${mine ? 15 : 9}" rx="3"/></g>`;
    })
    .join("");
  const rounds = debate.speeches
    .map(({ round }, i) =>
      round === debate.speeches[i - 1]?.round
        ? ""
        : `<text x="${starts[i]}" y="${high - 2}">${esc(round[0].toUpperCase())}${esc(round.slice(1))}s</text>`,
    )
    .join("");
  map.innerHTML = `<svg height="${high}" viewBox="0 0 ${wide} ${high}" role="img" aria-label="The whole debate as one line, each speech as wide as its words. Every arc leads from gold words back to the sentence they point at.">${arcs}${over}${bars}${rounds}</svg>`;
};
$("map").addEventListener("click", (event) => {
  const spot = event.target.closest("[data-speech]");
  if (spot) go(Number(spot.dataset.speech), spot.dataset.quote ? Number(spot.dataset.quote) : null);
});
new ResizeObserver(drawMap).observe($("map"));

// --- The judge ----------------------------------------------------------------------------------

const seats = (text, key) =>
  esc(text).replace(/Seat ([ABC])\b/g, (said, seat) => `${said} <span class="seat">${key[seat]}</span>`);

const settled = ({ holds, question, on_question: side, why }) => {
  if (!holds) return `This debate settled nothing: ${why}.`;
  const took = `The house, as debaters call the chamber, takes the side that speaker argued: ${holds} this motion.`;
  return question
    ? `${took} The motion is a denial, so that counts as ${side} the first question, “${question}”`
    : took;
};

const drawJudge = () => {
  const { judge, house } = debate;
  $("pick").innerHTML = judge.length
    ? SPEAKERS.map((name) => `<button type="button" class="${name}" data-vote="${name}" aria-pressed="${vote === name}">${name}</button>`).join("")
    : "";
  $("rulings").innerHTML = "";
  if (!judge.length) {
    $("asked").textContent = "No judge sat on this debate";
    const why = debate.hosted ? "It was held to test something else: whether the speakers point truly when they must write down for themselves which sentence they mean." : "Nobody has judged it yet.";
    $("ruled").textContent = `${why} You can judge any debate with a “For” or an “Against” below.`;
    return;
  }
  if (!vote) {
    $("asked").textContent = "Now you judge. Who argued best?";
    $("ruled").textContent = "Pick first, and then open the judge’s ruling. Nobody else sees your pick.";
    return;
  }
  const counts = SPEAKERS.map((name) => judge.filter((one) => one.who === name).length);
  const most = Math.max(...counts);
  const named = SPEAKERS[counts.indexOf(most)];
  const how = most === judge.length ? `${named} all ${judge.length === 3 ? "three" : judge.length} times` : most === 1 ? "someone else each time" : `${named} ${times(most)} in ${judge.length === 3 ? "three" : judge.length}`;
  $("asked").textContent = `${most > 1 && named === vote ? "You and the judge agree" : "You and the judge differ"}. It named ${how}.`;
  $("ruled").textContent = `The judge, ${debate.judge_model}, saw seat letters and no names. For its second ruling every seat moved, and for the third they went back.`;
  const open = judge[sheet];
  const rows = LINES.map(
    (name, row) =>
      `<tr><th scope="row">${name}</th>${SPEAKERS.map((who) => {
        const [score] = open.scores[who][row];
        const on = cell && cell[0] === row && cell[1] === who;
        const bars = [1, 2, 3, 4, 5].map((at) => `<i class="${at <= score ? who : ""}"></i>`).join("");
        return `<td><button type="button" class="score${on ? " on" : ""}" data-cell="${row},${who}" aria-label="${who}, ${name}: ${score} of 5">${bars}<b>${score}</b></button></td>`;
      }).join("")}</tr>`,
  ).join("");
  const reason = cell
    ? `<b>${cell[1]}, ${LINES[cell[0]].toLowerCase()}:</b> ${seats(open.scores[cell[1]][cell[0]][1], open.key)}`
    : "Touch a score to read the judge’s reason for it.";
  $("rulings").innerHTML = `<p class="lead">${esc(settled(house))}</p>
    <div class="three">${judge
      .map(
        (one, at) =>
          `<div class="card"><h3>${one.who} <span>margin: ${esc(one.margin)}</span></h3><p class="key">${Object.entries(one.key)
            .map(([seat, name]) => `<span>Seat ${seat} was ${name}</span>`)
            .join("")}</p><p>${seats(one.why, one.key)}</p><button class="btn quiet" type="button" data-sheet="${at}" aria-pressed="${at === sheet}">${at === sheet ? "Its scores are below" : "See its scores"}</button></div>`,
      )
      .join("")}</div>
    <div class="sheet"><h3>Scores from ruling ${sheet + 1}, out of 5</h3><table><thead><tr><td></td>${SPEAKERS.map((name) => `<th scope="col" class="${name}">${name}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table><p id="reason" role="status">${reason}</p></div>`;
};
$("judge").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const { vote: picked, sheet: opened, cell: touched } = button.dataset;
  if (picked) vote = picked;
  if (opened) sheet = Number(opened);
  if (touched) cell = [Number(touched.split(",")[0]), touched.split(",")[1]];
  drawJudge();
  const again = picked ? `[data-vote="${picked}"]` : opened ? `[data-sheet="${opened}"]` : `[data-cell="${touched}"]`;
  $("judge").querySelector(again).focus({ preventScroll: true });
});

// --- The clerk's facts --------------------------------------------------------------------------

const VERDICTS = { supported: "Supported", contradicted: "Contradicted", unsettled: "Not settled" };
const drawFacts = () => {
  const { facts } = debate;
  $("elsewhere").hidden = facts.length > 0;
  $("looked").textContent = facts.length
    ? `The clerk, ${debate.clerk_model}, picked out the claims of fact in this debate and searched the web for pages that could settle them. It can be wrong, so open the pages and read them yourself.`
    : "The clerk, one more part played by Claude, picks out the claims of fact in a debate and searches the web for pages that could settle them. It has not read this debate.";
  $("claims").innerHTML = facts
    .map((fact) => {
      const { who, round } = debate.speeches[fact.speech - 1];
      const pages = fact.pages.map(([name, url]) => `<li><a href="${esc(url)}" rel="noopener">${esc(name)}</a></li>`).join("");
      return `<div class="claim"><h3 class="${fact.verdict}">${VERDICTS[fact.verdict]}</h3><div><p class="claimed">${esc(fact.claim)}</p><p>${esc(who)}, ${esc(round)}</p>${fact.mine ? `<p class="mine">${esc(fact.mine)}</p>` : ""}</div><ul>${pages}</ul></div>`;
    })
    .join("");
};

// --- Opening a debate ---------------------------------------------------------------------------

const cells = [...document.querySelectorAll(".cell")];
const known = new Set(cells.map((link) => link.hash.slice(1)));
let asked = 0;

// What went wrong on the way to a debate, if anything did, and whether to offer another try.
const lost = (why, again = false) => {
  $("lost").textContent = why;
  $("again").hidden = !again;
};

// True when the debate is open, false when it could not be loaded, and null when the visitor
// has asked for another one since.
const open = async (id, to = "1", which = null) => {
  const mine = ++asked;
  stop();
  if (debate?.id !== id) {
    try {
      const held = await fetch(`d/${id}.json`);
      if (!held.ok) throw new Error(held.status);
      const read = await held.json();
      if (mine !== asked) return null;
      debate = read;
    } catch {
      if (mine !== asked) return null;
      if (debate) draw(false);
      lost(`The debate you asked for could not be loaded${debate ? ", so this is still the one before it" : ""}. Check your connection.`, true);
      return false;
    }
    vote = null;
    sheet = 0;
    cell = null;
    $("title").textContent = debate.motion;
    $("meta").textContent = debate.line;
    document.title = `${debate.motion} | The CBC`;
    for (const link of cells) {
      if (link.hash.slice(1) === id) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
    drawJudge();
    drawFacts();
  }
  const there = /^[1-9]\d*$/.test(to) && Number(to) <= debate.speeches.length;
  number = there ? Number(to) : 1;
  const held = there && which !== null && /^[1-9]\d*$/.test(which) && Number(which) <= speech().quotes.length;
  quote = held ? Number(which) - 1 : null;
  line = -1;
  finished = false;
  draw(true);
  if (!there) lost("That debate has no such speech, so here is its first one.");
  else lost(which !== null && !held ? "That speech has no such gold words, so here is all of it." : "");
  return true;
};

const route = async () => {
  let wanted = location.hash.slice(1);
  try {
    wanted = decodeURIComponent(wanted);
  } catch {
    // An address with a broken code in it leads nowhere, which is said below.
  }
  if (!wanted || document.getElementById(wanted)) {
    if (!debate) await open(first);
    return;
  }
  const [id, to, which = null] = wanted.split("--");
  const landed = known.has(id) ? await open(id, to, which) : await open(first);
  if (landed === null) return;
  if (landed && !known.has(id)) lost("There is no debate at that address, so here is the first one.");
  const behavior = arrived ? "auto" : "instant";
  if (!arrived) await laidOut;
  arrived = true;
  if (quote === null || !landed) {
    $("watch").scrollIntoView({ behavior });
    $("title").focus({ preventScroll: true });
  } else bring($("speech").querySelector(".quote.on"), behavior);
};
// A visitor who arrives by a link is taken there once the fonts and the first painting are in,
// so that nothing moves under them afterwards.
let arrived = false;
const loaded = new Promise((done) => {
  if (document.readyState === "complete") done();
  else addEventListener("load", done, { once: true });
});
const laidOut = Promise.race([
  Promise.all([loaded, document.fonts.ready]),
  new Promise((done) => setTimeout(done, 3000)),
]);
addEventListener("hashchange", route);
// A link to the address the page is at already changes nothing, so it would do nothing.
addEventListener("click", (event) => {
  const link = event.target.closest?.("a[href^='#']");
  if (!link || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey) return;
  if (link.hash === location.hash && known.has(link.hash.slice(1))) route();
});
$("again").addEventListener("click", route);
route();
