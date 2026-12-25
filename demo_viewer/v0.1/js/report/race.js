// The chart at the top of the page: one climbing line per model, ending at its average score.
// X runs through the grader's 15 checks (5 criteria on each of 3 tasks), Y is the score so far.
// Points come from summary_cache.criteria, which export_to_viewer.py copies from the judge report.

import { clear, el, svg } from "./dom.js";
import { familyIcon } from "./data.js";
import { rankedRows } from "./charts.js";

const MAX_LINES = 8; // more lines than validated colors would be unreadable
const CHECKS = [
  { key: "mechanics", label: "Parts move" },
  { key: "contacts", label: "Hands hold" },
  { key: "collisions", label: "No clipping" },
  { key: "anatomy", label: "Joints" },
  { key: "readability", label: "Clarity" },
];
const LINE_GAP = 3; // px between lines that run on top of each other
const LABEL_GAP = 30;

function shortTitle(tier) {
  return (tier.title || tier.id).replace(/^Tier \d+:\s*/, "");
}

export function raceHeadline(rows) {
  const ranked = rankedRows(rows);
  if (!ranked.length) return "No AI runs yet";
  const score = (r) => (r.mean * 10).toFixed(1);
  const leaders = ranked.filter((r) => score(r) === score(ranked[0])).map((r) => r.shortLabel);
  if (leaders.length > 3) return `${leaders.length} models share the lead with ${score(ranked[0])} out of 10`;
  const names = leaders.length > 1 ? `${leaders.slice(0, -1).join(", ")} and ${leaders[leaders.length - 1]}` : leaders[0];
  return `${names} ${leaders.length > 1 ? "lead" : "leads"} with ${score(ranked[0])} out of 10`;
}

// Score so far after every check, averaged over attempts. A rejected or timed-out run earns nothing.
function climb(row, tiers) {
  const perCheck = 10 / (tiers.length * CHECKS.length * 2);
  const values = [0];
  for (const tier of tiers) {
    const cells = row.attempts.map((r) => r.cells[tier.id]).filter((c) => c && c.reward !== null);
    for (const { key } of CHECKS) {
      const points = cells.length ? cells.reduce((a, c) => a + (c.criteria?.[key] ?? 0), 0) / cells.length : 0;
      values.push(values[values.length - 1] + points * perCheck);
    }
  }
  return values;
}

// Only rows whose checks add up to their score can be drawn: missing criteria must not fake a low line.
function drawable(row, tiers) {
  if (row.coverage < tiers.length) return null;
  const values = climb(row, tiers);
  return Math.abs(values[values.length - 1] - row.mean * 10) < 0.05 ? { row, values } : null;
}

function spread(items, gap, top, bottom) {
  items.forEach((it, i) => {
    it.ly = Math.max(it.y, i ? items[i - 1].ly + gap : top);
  });
  for (let i = items.length - 1; i >= 0; i -= 1) {
    items[i].ly = Math.min(items[i].ly, i === items.length - 1 ? bottom : items[i + 1].ly - gap);
  }
}

// opts: { rows, tiers, config, onSelect(modelId, tierId) }. Returns { shown, total }.
export function renderRace(host, { rows, tiers, config, onSelect }) {
  clear(host);
  const all = rankedRows(rows).map((row) => drawable(row, tiers)).filter(Boolean);
  const lines = all.slice(0, MAX_LINES);
  [...lines]
    .sort((a, b) => a.row.order - b.row.order)
    .forEach((line, i) => {
      line.color = `var(--line-${i + 1})`;
    });

  const width = Math.max(300, host.clientWidth);
  const narrow = width < 640;
  const height = narrow ? 340 : 430;
  const m = { top: 14, right: narrow ? 74 : 226, bottom: 34, left: 28 };
  const pw = width - m.left - m.right;
  const ph = height - m.top - m.bottom;
  const steps = tiers.length * CHECKS.length;
  const x = (i) => m.left + (pw * i) / steps;
  const y = (v) => m.top + ph * (1 - v / 10);
  const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "group", "aria-label": "Score so far after each of the 15 checks, one line per model" });

  for (const v of [0, 2, 4, 6, 8, 10]) {
    root.appendChild(svg("line", { x1: m.left, x2: m.left + pw, y1: y(v), y2: y(v), class: v ? "race-grid" : "race-base" }));
    root.appendChild(svg("text", { x: m.left - 9, y: y(v) + 4, class: "race-text", "text-anchor": "end" }, String(v)));
  }
  tiers.forEach((tier, t) => {
    const mid = x((t + 0.5) * CHECKS.length);
    if (t) root.appendChild(svg("line", { x1: x(t * CHECKS.length), x2: x(t * CHECKS.length), y1: m.top, y2: m.top + ph, class: "race-base" }));
    root.appendChild(svg("text", { x: mid, y: height - 8, class: "race-task", "text-anchor": "middle" }, narrow ? shortTitle(tier).split(" ").pop() : shortTitle(tier)));
  });
  root.appendChild(svg("path", { d: `M${x(0)} ${y(0)}L${x(steps)} ${y(10)}`, class: "race-perfect" }));
  root.appendChild(svg("text", { x: x(steps) + 8, y: y(10) + 4, class: "race-text" }, narrow ? "perfect" : "Perfect run · 10"));

  // Lines that share a stretch run side by side instead of hiding each other. The leader
  // is exact; the others sit a few pixels lower, so no line rises above the perfect run.
  const gap = Math.min(LINE_GAP, 15 / Math.max(1, lines.length - 1));
  lines.forEach((line, i) => {
    line.shift = i * gap;
    line.y = y(line.values[steps]) + line.shift;
    line.parts = [svg("path", { d: line.values.map((v, k) => `${k ? "L" : "M"}${x(k).toFixed(1)} ${(y(v) + line.shift * Math.min(1, k)).toFixed(1)}`).join(""), class: "race-line", style: `stroke:${line.color}` })];
  });
  for (const line of [...lines].reverse()) root.appendChild(line.parts[0]);

  spread(lines, LABEL_GAP, m.top + 34, m.top + ph - 10);
  const trace = (hot) => {
    host.classList.toggle("is-tracing", Boolean(hot));
    for (const line of lines) for (const part of line.parts) part.classList.toggle("is-dim", Boolean(hot) && line !== hot);
  };
  const last = tiers[tiers.length - 1];
  for (const line of lines) {
    const { row } = line;
    const cx = x(steps) + (narrow ? 20 : 34);
    const score = (row.mean * 10).toFixed(1);
    const end = svg("g", { class: "race-end", tabindex: 0, role: "button", "aria-label": `${row.fullLabel}: ${score} out of 10. Play its ${shortTitle(last)} run.` });
    end.appendChild(svg("path", { d: `M${x(steps)} ${line.y}L${cx - 13} ${line.ly}`, class: "race-leader", style: `stroke:${line.color}` }));
    end.appendChild(svg("rect", { x: cx - 14, y: line.ly - 14, width: width - cx + 12, height: 28, rx: 6, class: "race-hit" }));
    end.appendChild(svg("circle", { cx, cy: line.ly, r: 12, class: "race-ring", style: `stroke:${line.color}` }));
    const icon = familyIcon(row, config);
    if (icon) end.appendChild(svg("image", { href: icon, x: cx - 7, y: line.ly - 7, width: 14, height: 14 }));
    end.appendChild(svg("text", { x: cx + 19, y: line.ly + 5, class: "race-score" }, score));
    if (!narrow) end.appendChild(svg("text", { x: cx + 48, y: line.ly + 5, class: "race-name" }, row.shortLabel));
    const play = () => onSelect((row.attempts.find((r) => r.cells[last.id]) || row).id, last.id);
    end.addEventListener("click", play);
    end.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter" && ev.key !== " ") return;
      ev.preventDefault();
      play();
    });
    for (const [on, off] of [["pointerenter", "pointerleave"], ["focus", "blur"]]) {
      end.addEventListener(on, () => trace(line));
      end.addEventListener(off, () => trace(null));
    }
    line.parts.push(end);
    root.appendChild(end);
  }

  // Hover: values of every line at the nearest check.
  const cursor = svg("line", { y1: m.top, y2: m.top + ph, class: "race-cursor", visibility: "hidden" });
  root.appendChild(cursor);
  const tip = el("div", "race-tip");
  tip.hidden = true;
  const area = svg("rect", { x: m.left, y: m.top, width: pw, height: ph, class: "race-hit" });
  area.addEventListener("pointermove", (ev) => {
    const left = ev.clientX - root.getBoundingClientRect().left;
    const k = Math.max(1, Math.min(steps, Math.round(((left - m.left) / pw) * steps)));
    cursor.setAttribute("x1", x(k));
    cursor.setAttribute("x2", x(k));
    cursor.setAttribute("visibility", "visible");
    clear(tip);
    tip.appendChild(el("strong", "", `${shortTitle(tiers[Math.floor((k - 1) / CHECKS.length)])}: ${CHECKS[(k - 1) % CHECKS.length].label.toLowerCase()}`));
    for (const line of lines) {
      const item = el("div");
      const key = el("i");
      key.style.background = line.color;
      item.append(key, el("span", "", line.row.shortLabel), el("b", "", line.values[k].toFixed(1)));
      tip.appendChild(item);
    }
    tip.hidden = false;
    tip.style.left = `${x(k) > width / 2 ? x(k) - 244 : x(k) + 14}px`;
  });
  area.addEventListener("pointerleave", () => {
    tip.hidden = true;
    cursor.setAttribute("visibility", "hidden");
  });
  root.appendChild(area);
  host.append(root, tip);

  // On phones the names do not fit next to the lines.
  if (narrow) {
    const legend = el("div", "rank-legend");
    for (const line of lines) {
      const item = el("span", "rank-legend-item");
      const key = el("i", "rank-key");
      key.style.background = line.color;
      item.append(key, el("span", "", line.row.shortLabel));
      legend.appendChild(item);
    }
    host.appendChild(legend);
  }
  return { shown: lines.length, total: all.length };
}
