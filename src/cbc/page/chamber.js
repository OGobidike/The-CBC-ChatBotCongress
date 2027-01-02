// The light on a painting: it falls on whoever is speaking, and a gold arc runs from the speaker
// to the one who is quoted. Places are in the painting's own pixels: the top of each head, and
// the middle of each figure.
export const HALL = {
  size: [1024, 760],
  heads: { Broad: [215, 250], Cicero: [540, 234], Omnibus: [868, 246] },
  figures: { Broad: [190, 430], Cicero: [520, 430], Omnibus: [850, 450] },
  spread: [215, 330],
};
export const STAGE = {
  size: [1536, 503],
  heads: { Broad: [482, 134], Cicero: [776, 132], Omnibus: [1084, 104] },
  figures: { Broad: [452, 300], Cicero: [768, 300], Omnibus: [1084, 300] },
  spread: [205, 330],
  names: 486,
};

const arc = (from, to) => {
  const [x, y] = from;
  const [far, top] = to;
  if (x === far) return `M${x - 34} ${y}C${x - 96} ${y - 120} ${x + 96} ${y - 120} ${x + 34} ${y - 6}`;
  const high = Math.max(4, Math.min(y, top) - 46 - Math.abs(x - far) * 0.16);
  return `M${x} ${y - 8}C${x} ${high} ${far} ${high} ${far} ${top - 16}`;
};

export const chamber = (frame, { size, heads, figures, spread, names }) => {
  const [wide, high] = size;
  const id = `light-${frame.id}`;
  const who = Object.keys(heads);
  frame.insertAdjacentHTML(
    "beforeend",
    `<svg viewBox="0 0 ${wide} ${high}" preserveAspectRatio="xMidYMin slice" aria-hidden="true">
      <defs>
        <radialGradient id="${id}-edge"><stop offset=".6" stop-color="#000"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>
        <mask id="${id}"><rect width="${wide}" height="${high}" fill="#fff"/>${who
          .map((name) => {
            const [x, y] = figures[name];
            return `<ellipse class="spot" data-who="${name}" cx="${x}" cy="${y}" rx="${spread[0]}" ry="${spread[1]}" fill="url(#${id}-edge)"/>`;
          })
          .join("")}</mask>
      </defs>
      <rect class="dark" width="${wide}" height="${high}" mask="url(#${id})"/>
      ${names ? who.map((name) => `<text x="${figures[name][0]}" y="${names}" text-anchor="middle">${name}</text>`).join("") : ""}
      <g class="arc"></g>
    </svg>`,
  );
  const spots = [...frame.querySelectorAll(".spot")];
  const line = frame.querySelector(".arc");
  let drawn = "";
  return (speaker, quoted = null) => {
    frame.classList.toggle("lit", Boolean(speaker));
    for (const spot of spots) {
      spot.classList.toggle("on", spot.dataset.who === speaker || spot.dataset.who === quoted);
    }
    const way = speaker && quoted ? arc(heads[speaker], heads[quoted]) : "";
    if (way === drawn) return;
    drawn = way;
    const [x, y] = way ? heads[quoted] : [0, 0];
    const end = speaker === quoted ? x + 34 : x;
    line.innerHTML = way
      ? `<path class="under" pathLength="1" d="${way}"/><path pathLength="1" d="${way}"/><circle cx="${end}" cy="${y - 10}" r="11"/>`
      : "";
  };
};
