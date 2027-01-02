// Day and night. It runs before the page is drawn, so nobody sees the wrong light first.
{
  const root = document.documentElement;
  const night = matchMedia("(prefers-color-scheme: dark)");
  let kept = null;
  try {
    kept = localStorage.getItem("cbc-light");
  } catch {
    // A browser may keep nothing for a page. The light then follows the device.
  }

  const set = (light) => {
    root.dataset.light = light;
    for (const source of document.querySelectorAll("source[data-night]")) {
      source.media = light === "night" ? "all" : "not all";
    }
    const button = document.getElementById("light");
    if (button) {
      button.textContent = light === "night" ? "Day" : "Night";
      button.setAttribute("aria-label", light === "night" ? "Show it by day" : "Show it by night");
    }
  };

  // The paintings in sight are fetched in the other light first, so that one fades into the other.
  const ready = (light) => {
    const near = [...document.querySelectorAll("picture")].filter((picture) => {
      const box = picture.getBoundingClientRect();
      return box.bottom > 0 && box.top < innerHeight;
    });
    const fetched = near.map((picture) => {
      const painting = new Image();
      const source = picture.querySelector("source");
      painting.src = light === "night" ? source.srcset : picture.querySelector("img").getAttribute("src");
      return painting.decode().catch(() => {});
    });
    return Promise.race([Promise.all(fetched), new Promise((done) => setTimeout(done, 1500))]);
  };

  const now = () => kept ?? (night.matches ? "night" : "day");
  set(now());
  night.addEventListener("change", () => set(now()));
  addEventListener("DOMContentLoaded", () => {
    set(now());
    document.getElementById("light").addEventListener("click", async () => {
      kept = root.dataset.light === "night" ? "day" : "night";
      try {
        localStorage.setItem("cbc-light", kept);
      } catch {
        // Kept for this visit only.
      }
      await ready(kept);
      const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (document.startViewTransition && !still) document.startViewTransition(() => set(kept));
      else set(kept);
    });
  });
}
