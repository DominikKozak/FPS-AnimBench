// Mouse pointers of people who vote, as in the film. Decoration only: they are scattered by a fixed formula, not by real votes.
import { el } from "./dom.js";

const rand = (n) => { const x = Math.sin(n * 127.1 + 11.7) * 43758.5453; return x - Math.floor(x); };

// Fills every element with data-pointers="count". Optional, in percent: data-area="left,top,right,bottom" and data-gap="top,bottom", a band kept free for the text.
export function scatterPointers() {
  document.querySelectorAll("[data-pointers]").forEach((host, h) => {
    const [x0, y0, x1, y1] = (host.dataset.area || "4,6,96,90").split(",").map(Number), [g0, g1] = (host.dataset.gap || "0,0").split(",").map(Number);
    for (let i = 0; i < Number(host.dataset.pointers); i += 1) {
      const p = el("span", "pointer"), n = i + h * 40;
      p.setAttribute("aria-hidden", "true");
      p.style.setProperty("--x", `${x0 + (x1 - x0) * rand(n * 3.1 + 1)}%`);
      const y = y0 + (y1 - y0 - (g1 - g0)) * rand(n * 5.3 + 2);
      p.style.setProperty("--y", `${y > g0 && g1 ? y + g1 - g0 : y}%`);
      p.style.setProperty("--s", `${i === 0 ? 52 : 22 + 14 * rand(n + 0.5)}px`);
      p.style.setProperty("--d", `${(rand(n * 7.7) * 4.2).toFixed(2)}s`);
      host.appendChild(p);
    }
  });
}
