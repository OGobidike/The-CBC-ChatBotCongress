// The check a visitor can try to fool. It follows the program's own rule: every letter counts,
// and white space does not.
const squeezed = (text) => text.replace(/\s+/g, "");

export const exact = (said, held) => squeezed(said) === squeezed(held);

// Both texts, word by word: which words are the same, which were added and which are missing.
export const difference = (said, held) => {
  const ours = said.split(/\s+/).filter(Boolean);
  const theirs = held.split(/\s+/).filter(Boolean);
  const alike = Array.from({ length: ours.length + 1 }, () => new Array(theirs.length + 1).fill(0));
  for (let i = ours.length - 1; i >= 0; i--) {
    for (let j = theirs.length - 1; j >= 0; j--) {
      alike[i][j] =
        ours[i] === theirs[j]
          ? alike[i + 1][j + 1] + 1
          : Math.max(alike[i + 1][j], alike[i][j + 1]);
    }
  }
  const parts = [];
  let i = 0;
  let j = 0;
  while (i < ours.length || j < theirs.length) {
    if (i < ours.length && j < theirs.length && ours[i] === theirs[j]) {
      parts.push(["same", ours[i++]]);
      j++;
    } else if (i < ours.length && (j === theirs.length || alike[i + 1][j] >= alike[i][j + 1])) {
      parts.push(["added", ours[i++]]);
    } else {
      parts.push(["missing", theirs[j++]]);
    }
  }
  return parts;
};
