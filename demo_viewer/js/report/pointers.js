// Mouse pointers of people who vote, as in the film. Decoration only: they are scattered by a fixed formula, not by real votes.
import { el } from "./dom.js";

const rand = (n) => { const x = Math.sin(n * 127.1 + 11.7) * 43758.5453; return x - Math.floor(x); };

// Fills every element with data-pointers="count". With data-roam="1,4" they also fly around that area and click, resting 1 to 4 seconds in between.
// Optional, in percent: data-area="left,top,right,bottom" and data-gap="top,bottom", a band kept free for the text.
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
    if (host.dataset.roam && !matchMedia("(prefers-reduced-motion: reduce)").matches) roam(host, [x0, y0, x1, y1]);
  });
}

const between = (a, b) => a + (b - a) * Math.random();
const spot = (p) => [parseFloat(p.style.getPropertyValue("--x")), parseFloat(p.style.getPropertyValue("--y"))];

// Out of a few random places takes the one furthest from the other pointers, so they do not pile up.
function freeSpot(p, all, [x0, y0, x1, y1]) {
  let best = null, bestGap = -1;
  for (let i = 0; i < 6; i += 1) {
    const x = between(x0, x1), y = between(y0, y1);
    const gap = Math.min(...all.filter((o) => o.offsetParent).map((o) => { const [ox, oy] = spot(o); return Math.hypot((x - ox) / (x1 - x0), (y - oy) / (y1 - y0)); }));
    if (gap > bestGap) { bestGap = gap; best = [x, y]; }
  }
  return best;
}

function click(p) {
  p.animate([{ transform: "scale(1)" }, { transform: "scale(0.84)" }, { transform: "scale(1)" }], { duration: 240, easing: "ease-out" });
  p.animate([{ opacity: 0.9, transform: "translate(-50%, -50%) scale(0.2)" }, { opacity: 0, transform: "translate(-50%, -50%) scale(1)" }], { duration: 750, easing: "ease-out", pseudoElement: "::before" });
}

function roam(host, area) {
  const [restMin, restMax] = host.dataset.roam.split(",").map(Number), all = [...host.querySelectorAll(".pointer")];
  let visible = false;
  const fly = async (p) => {
    if (p.offsetParent) {
      const fromX = p.offsetLeft, fromY = p.offsetTop, [x, y] = freeSpot(p, all, area);
      p.style.setProperty("--x", `${x}%`);
      p.style.setProperty("--y", `${y}%`);
      const dx = fromX - p.offsetLeft, dy = fromY - p.offsetTop, duration = 520 + 1.9 * Math.hypot(dx, dy);
      // A different pace across and down bends the path, the way a hand moves a mouse.
      const flat = "cubic-bezier(0.3, 0, 0.15, 1)", late = "cubic-bezier(0.6, 0, 0.2, 1)", swap = Math.random() < 0.5;
      p.animate({ translate: [`${dx}px 0px`, "0px 0px"] }, { duration, easing: swap ? late : flat, composite: "add" });
      await p.animate({ translate: [`0px ${dy}px`, "0px 0px"] }, { duration, easing: swap ? flat : late, composite: "add" }).finished;
      click(p);
    }
    next(p);
  };
  const next = (p, wait = between(restMin, restMax)) => { p.timer = setTimeout(() => { p.timer = 0; if (visible) fly(p); }, wait * 1000); };
  all.forEach((p) => p.classList.add("roams"));
  // They rest while the block is off screen.
  new IntersectionObserver(([entry]) => {
    const was = visible;
    visible = entry.isIntersecting;
    if (visible && !was) all.forEach((p) => { if (!p.timer && !p.getAnimations().length) next(p, between(0.1, restMax)); });
  }).observe(host);
}
