// Hand-built SVG charts (no chart library): scores by task and where runs end.
// Colors come from CSS custom properties so the palette lives in report.css.
//
// Up to MAX_COLORED configurations each get their own color and an end label. Beyond that a
// categorical palette stops being distinguishable, so every configuration becomes a lettered
// neutral dot and only the highlighted one is drawn in color with its line.

import { clear, el, fmtReward, fmtScore, svg } from "./dom.js";
import { cellScore, isAiRow, runOutcome } from "./data.js";

const MAX_COLORED = 4;
const SVG_MIN_WIDTH_MANY = 520;

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

function createTooltip(container) {
  const tip = el("div", "chart-tip");
  tip.setAttribute("role", "status");
  tip.hidden = true;
  container.appendChild(tip);
  return {
    show(lines, x, y) {
      clear(tip);
      lines.filter(Boolean).forEach((line, i) => tip.appendChild(el("div", i === 0 ? "chart-tip-title" : "chart-tip-line", line)));
      tip.hidden = false;
      const cw = container.clientWidth;
      const tw = tip.offsetWidth;
      const left = Math.max(4, Math.min(cw - tw - 4, x - tw / 2));
      tip.style.left = `${left}px`;
      const above = y - tip.offsetHeight - 14;
      tip.style.top = `${above >= 0 ? above : y + 16}px`;
    },
    hide() {
      tip.hidden = true;
    },
  };
}

function letter(i) {
  return i < 26 ? String.fromCharCode(65 + i) : `${String.fromCharCode(64 + Math.floor(i / 26))}${String.fromCharCode(65 + (i % 26))}`;
}

// Chart identity of every row. Follows manifest order, so a score change never recolors a model.
// Returns { many, styles: Map(rowId -> { color, dashed, calibration, key }) }.
export function chartIdentity(rows, manifest) {
  const order = new Map(manifest.models.map((m, i) => [m.id, i]));
  const sorted = [...rows].sort((a, b) => order.get(a.id) - order.get(b.id));
  const many = rows.filter(isAiRow).length > MAX_COLORED;
  const slots = [1, 2, 3, 4].map((i) => cssVar(`--series-${i}`, "#2A64B0"));
  const styles = new Map();
  let slot = 0;
  for (const row of sorted) {
    if (!isAiRow(row)) {
      styles.set(row.id, { color: cssVar("--series-calibration", "#A9A69E"), dashed: true, calibration: true, key: null });
      continue;
    }
    styles.set(row.id, {
      color: many ? cssVar("--series-1", "#2A64B0") : slots[slot],
      dashed: row.evidence === "provisional",
      calibration: false,
      key: many ? letter(slot) : null,
    });
    slot += 1;
  }
  return { many, styles };
}

// Pushes labels apart vertically (min gap) while keeping them inside [top, bottom].
function spreadLabels(labels, minGap, top, bottom) {
  labels.sort((a, b) => a.y - b.y || a.order - b.order);
  labels.forEach((l, i) => {
    l.ly = Math.max(l.y, i ? labels[i - 1].ly + minGap : top);
  });
  for (let i = labels.length - 1; i >= 0; i -= 1) {
    const limit = i === labels.length - 1 ? bottom : labels[i + 1].ly - minGap;
    labels[i].ly = Math.min(labels[i].ly, limit);
  }
}

// Rows of one task whose scores are closer than `gap` points (their dots would touch), as groups
// that are drawn side by side in legend order.
function tieGroups(rows, tierId, order, gap) {
  const scored = rows.filter((r) => r.scores[tierId]).sort((a, b) => b.scores[tierId].mean - a.scores[tierId].mean);
  const groups = [];
  for (const row of scored) {
    const last = groups[groups.length - 1];
    if (last && last[last.length - 1].scores[tierId].mean - row.scores[tierId].mean < gap) last.push(row);
    else groups.push([row]);
  }
  for (const g of groups) g.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id));
  return groups;
}

// Averages in one group can differ by a fraction, so the label shows the range then.
function groupValue(group) {
  const values = [...new Set(group.map((p) => fmtScore(p.score.mean)))];
  return values.length === 1 ? values[0] : `${fmtScore(Math.min(...group.map((p) => p.score.mean)))}–${fmtScore(Math.max(...group.map((p) => p.score.mean)))}`;
}

// opts: { rows, tiers, identity, showCalibration, highlightId, onSelect(modelId, tierId), onHighlight(rowId|null) }
export function renderScoreChart(container, { rows, tiers, identity, showCalibration, highlightId, onSelect, onHighlight }) {
  clear(container);
  const { many, styles } = identity;
  const visible = rows.filter((r) => isAiRow(r) || showCalibration);
  const r = many ? 8 : 5.5;
  const groupsByTier = tiers.map((tier) => tieGroups(visible, tier.id, [...styles.keys()], many ? 0.7 : 0.45));
  // Every column is wide enough for its largest group of tied dots; spare width is shared equally.
  const colMin = groupsByTier.map((groups) => Math.max(1, ...groups.map((g) => g.length)) * (r * 2 + 3) + 30);
  const minWidth = many ? Math.max(SVG_MIN_WIDTH_MANY, colMin.reduce((a, v) => a + v, 0) + 46) : 300;
  const width = Math.max(minWidth, container.clientWidth);
  const narrow = width < 560;
  const height = many ? 460 : narrow ? 280 : 320;
  const m = { top: 30, right: many ? 12 : narrow ? 96 : 140, bottom: 38, left: 34 };
  const pw = width - m.left - m.right;
  const ph = height - m.top - m.bottom;
  const spare = (pw - colMin.reduce((a, v) => a + v, 0)) / tiers.length;
  const colW = colMin.map((v) => v + spare);
  const xAt = (i) => m.left + colW.slice(0, i).reduce((a, v) => a + v, 0) + colW[i] / 2;
  const yAt = (score10) => m.top + ph * (1 - score10 / 10);

  const scroller = el("div", "chart-scroll");
  const root = svg("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    role: "group",
    "aria-label": "Score out of 10 by task for each configuration. The table below lists the same values.",
  });
  scroller.appendChild(root);

  for (const v of [0, 2, 4, 6, 8, 10]) {
    root.appendChild(svg("line", { x1: m.left, x2: m.left + pw, y1: yAt(v), y2: yAt(v), class: v === 0 ? "axis-line" : "grid-line" }));
    root.appendChild(svg("text", { x: m.left - 8, y: yAt(v) + 4, class: "tick", "text-anchor": "end" }, String(v)));
  }
  tiers.forEach((t, i) => {
    const label = narrow ? `T${i + 1}` : t.short_label || t.title || t.id;
    root.appendChild(svg("text", { x: xAt(i), y: height - 12, class: "tick tick-x", "text-anchor": "middle" }, label));
  });

  // One point per configuration and task. Equal scores sit side by side, never on top of each other.
  const points = new Map(visible.map((row) => [row.id, []]));
  const groups = [];
  tiers.forEach((tier, i) => {
    for (const tied of groupsByTier[i]) {
      const group = tied.map((row) => ({ row, tier, i, score: row.scores[tier.id], y: yAt(row.scores[tier.id].mean) }));
      const step = r * 2 + 3;
      group.forEach((p, k) => {
        p.x = xAt(i) + (k - (group.length - 1) / 2) * step;
        points.get(p.row.id)[i] = p;
      });
      groups.push(group);
    }
  });

  // Lines join consecutive tasks of one configuration; with many configurations only the highlighted one.
  const lineLayer = svg("g");
  root.appendChild(lineLayer);
  const hot = many ? highlightId : null;
  for (const row of visible) {
    if (many && row.id !== hot) continue;
    const style = styles.get(row.id);
    const pts = points.get(row.id);
    for (let i = 0; i < tiers.length - 1; i += 1) {
      if (!pts[i] || !pts[i + 1]) continue;
      lineLayer.appendChild(
        svg("line", {
          x1: pts[i].x,
          y1: pts[i].y,
          x2: pts[i + 1].x,
          y2: pts[i + 1].y,
          stroke: style.color,
          "stroke-width": 2,
          "stroke-linecap": "round",
          "stroke-dasharray": style.dashed ? "5 4" : null,
        })
      );
    }
  }

  // Range over repeated attempts (lowest to highest score), drawn behind the mean.
  for (const p of groups.flat()) {
    if (p.score.n < 2 || p.score.max === p.score.min) continue;
    const [y1, y2] = [yAt(p.score.max), yAt(p.score.min)];
    const muted = many && p.row.id !== hot;
    const range = svg("g", { class: "range", stroke: muted ? cssVar("--ink-3", "#8A877E") : styles.get(p.row.id).color });
    range.appendChild(svg("line", { x1: p.x, x2: p.x, y1, y2 }));
    for (const y of [y1, y2]) range.appendChild(svg("line", { x1: p.x - 4, x2: p.x + 4, y1: y, y2: y }));
    root.appendChild(range);
  }

  const tip = createTooltip(container);
  for (const group of groups) {
    for (const p of group) {
      const { row, tier, score } = p;
      const style = styles.get(row.id);
      const on = row.id === hot;
      const scoreText = `${fmtScore(score.mean)}/10`;
      const g = svg("g", {
        class: `point${many ? " is-lettered" : ""}${on ? " is-hot" : ""}${style.calibration ? " is-calibration" : ""}`,
        tabindex: 0,
        role: "button",
        "aria-label": `${row.fullLabel}, ${tier.title}: ${scoreText}. Play this run.`,
      });
      g.appendChild(svg("circle", { cx: p.x, cy: p.y, r: Math.max(r + 1, 11), class: "hit" }));
      const filled = !many || on || style.calibration;
      g.appendChild(svg("circle", { cx: p.x, cy: p.y, r, fill: filled ? style.color : null, class: filled ? "dot" : "dot dot-hollow" }));
      if (style.key) g.appendChild(svg("text", { x: p.x, y: p.y + 3.2, class: "dot-key", "text-anchor": "middle" }, style.key));
      const lines = [
        row.fullLabel,
        row.metaText,
        `${tier.title}: ${scoreText}`,
        score.n > 1 ? `Mean of ${score.n} attempts (${score.values.map(fmtScore).join(", ")})` : `Reward ${fmtReward(score.mean / 10)}`,
        "Click to play this run",
      ];
      const show = () => tip.show(lines, p.x - scroller.scrollLeft, p.y);
      g.addEventListener("pointerenter", show);
      g.addEventListener("focus", show);
      g.addEventListener("pointerleave", () => tip.hide());
      g.addEventListener("blur", () => tip.hide());
      const activate = () => {
        if (many && isAiRow(row)) onHighlight?.(row.id);
        onSelect?.(row.id, tier.id);
      };
      g.addEventListener("click", activate);
      g.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          activate();
        }
      });
      root.appendChild(g);
    }
    // One value per group, centered above it, so tied dots share one label that no line crosses.
    const cx = (group[0].x + group[group.length - 1].x) / 2;
    const top = Math.min(...group.map((p) => p.y));
    root.appendChild(svg("text", { x: cx, y: top - r - 5, class: "val-label", "text-anchor": "middle" }, groupValue(group)));
  }

  if (!many) {
    const labels = [];
    const lastTier = tiers.length - 1;
    visible.forEach((row, order) => {
      const p = points.get(row.id)[lastTier];
      if (p) labels.push({ y: p.y, order, text: row.shortLabel });
    });
    // The labels start right of every last-task group, so the leader line only bridges real shifts.
    const lx = Math.max(...groups.filter((g) => g[0].i === lastTier).map((g) => g[g.length - 1].x), 0) + r + 10;
    spreadLabels(labels, 16, m.top, m.top + ph);
    for (const lab of labels) {
      if (Math.abs(lab.ly - lab.y) > 2) root.appendChild(svg("line", { x1: lx - 8, y1: lab.y, x2: lx - 2, y2: lab.ly, class: "leader" }));
      root.appendChild(svg("text", { x: lx, y: lab.ly + 4, class: "end-label" }, lab.text));
    }
  }
  container.appendChild(scroller);
}

// Legend: colored keys for few configurations, lettered highlight buttons for many.
export function renderScoreLegend(container, { rows, identity, showCalibration, highlightId, onHighlight }) {
  clear(container);
  const { many, styles } = identity;
  container.classList.toggle("is-many", many);
  const ordered = [...styles.keys()].map((id) => rows.find((r) => r.id === id));
  for (const row of ordered) {
    const style = styles.get(row.id);
    if (style.calibration && !showCalibration) continue;
    if (many && !style.calibration) {
      const on = row.id === highlightId;
      const btn = el("button", `legend-btn${on ? " is-hot" : ""}`);
      btn.type = "button";
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      btn.appendChild(el("span", "legend-key", style.key));
      btn.appendChild(el("span", "", row.shortLabel));
      btn.addEventListener("click", () => onHighlight?.(on ? null : row.id));
      container.appendChild(btn);
      continue;
    }
    const item = el("span", "legend-item");
    const key = svg("svg", { width: 22, height: 10, "aria-hidden": "true" });
    key.appendChild(
      svg("line", { x1: 1, y1: 5, x2: 21, y2: 5, stroke: style.color, "stroke-width": 2, "stroke-linecap": "round", "stroke-dasharray": style.dashed ? "5 4" : null })
    );
    item.appendChild(key);
    item.appendChild(el("span", "", row.shortLabel));
    container.appendChild(item);
  }
}

const OUTCOMES = [
  { id: "clean", label: "No hard failure", tone: "pass" },
  { id: "incomplete", label: "Incomplete grip or mechanics", tone: "warn" },
  { id: "telekinesis", label: "Parts move without contact", tone: "contact" },
  { id: "collision", label: "Hand clips through the weapon", tone: "fail" },
  { id: "timeout", label: "Ran out of time", tone: "critical" },
  { id: "prefilter", label: "Rejected before scoring", tone: "critical" },
];
const OUTCOME_CHIP_LIMIT = 6;

export function renderOutcomes(container, sub, { allRows, tiers, config, onSelect }) {
  clear(container);
  const ai = allRows.filter(isAiRow);
  const pool = ai.length ? ai : allRows;
  const buckets = new Map(OUTCOMES.map((o) => [o.id, []]));
  let total = 0;
  for (const row of pool) {
    tiers.forEach((t, i) => {
      const cell = row.cells[t.id];
      if (!cell) return;
      total += 1;
      buckets.get(runOutcome(cell, config)).push({ row, tier: t, label: `${row.shortLabel}${row.repeatOf ? ` #${row.attempt}` : ""} · T${i + 1}`, cell });
    });
  }
  sub.textContent = `First hard failure of each run, out of ${total} ${ai.length ? "AI runs" : "exported runs"}.`;

  const list = el("div", "outcome-list");
  for (const o of OUTCOMES) {
    const runs = buckets.get(o.id);
    if (!runs.length) continue;
    const row = el("div", "outcome-row");
    row.appendChild(el("span", "outcome-label", o.label));
    const track = el("span", "outcome-track");
    const bar = el("span", `outcome-bar tone-${o.tone}`);
    bar.style.width = `${(runs.length / total) * 100}%`;
    track.appendChild(bar);
    track.appendChild(el("span", "outcome-value", `${runs.length} of ${total}`));
    row.appendChild(track);
    const chips = el("div", "outcome-runs");
    const addChip = (run) => {
      const btn = el("button", "run-chip", run.label);
      btn.type = "button";
      btn.title = `Play this run (${cellScore(run.cell)}/${run.cell.maxScore})`;
      btn.addEventListener("click", () => onSelect(run.row.id, run.tier.id));
      chips.appendChild(btn);
    };
    runs.slice(0, OUTCOME_CHIP_LIMIT).forEach(addChip);
    if (runs.length > OUTCOME_CHIP_LIMIT) {
      const more = el("button", "run-chip run-chip-more", `+${runs.length - OUTCOME_CHIP_LIMIT} more`);
      more.type = "button";
      more.addEventListener("click", () => {
        more.remove();
        runs.slice(OUTCOME_CHIP_LIMIT).forEach(addChip);
      });
      chips.appendChild(more);
    }
    row.appendChild(chips);
    list.appendChild(row);
  }
  container.appendChild(list);
  const none = OUTCOMES.filter((o) => !buckets.get(o.id).length).map((o) => o.label.toLowerCase());
  if (none.length) container.appendChild(el("p", "outcome-none", `No runs: ${none.join(", ")}.`));
}
