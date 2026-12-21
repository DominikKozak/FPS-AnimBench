// Hand-built SVG charts (no chart library): score-by-tier slope chart and run outcomes.
// Colors come from CSS custom properties so the palette lives in report.css.

import { clear, el, fmtReward, svg } from "./dom.js";
import { EVIDENCE, judgeLabel, runOutcome } from "./data.js";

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
      lines.forEach((line, i) => tip.appendChild(el("div", i === 0 ? "chart-tip-title" : "chart-tip-line", line)));
      tip.hidden = false;
      const cw = container.clientWidth;
      const tw = tip.offsetWidth;
      const left = Math.max(4, Math.min(cw - tw - 4, x - tw / 2));
      tip.style.left = `${left}px`;
      tip.style.top = `${Math.max(4, y - tip.offsetHeight - 12)}px`;
    },
    hide() {
      tip.hidden = true;
    },
  };
}

// Series color follows the entity (fixed slot by first appearance), never its rank.
function seriesColors(rows) {
  const slots = [1, 2, 3, 4].map((i) => cssVar(`--series-${i}`, "#2A64B0"));
  const calib = cssVar("--series-calibration", "#A9A69E");
  const map = new Map();
  let slot = 0;
  for (const row of rows) {
    const isCalib = row.evidence === "fixture" || row.evidence === "baseline";
    if (isCalib) {
      map.set(row.id, { color: calib, dashed: true, calibration: true });
    } else {
      map.set(row.id, { color: slots[slot % slots.length], dashed: row.evidence === "provisional", calibration: false });
      slot += 1;
    }
  }
  return map;
}

// rows: leaderboard rows; tiers: manifest tiers; opts: { showCalibration, onSelect(modelId, tierId) }
export function renderSlopeChart(container, { rows, tiers, showCalibration, onSelect }) {
  clear(container);
  const visible = rows.filter((r) => showCalibration || !(r.evidence === "fixture" || r.evidence === "baseline"));
  const colors = seriesColors(rows);
  const width = Math.max(300, container.clientWidth);
  const narrow = width < 560;
  const height = narrow ? 260 : 300;
  const m = { top: 26, right: narrow ? 104 : 156, bottom: 40, left: 42 };
  const pw = width - m.left - m.right;
  const ph = height - m.top - m.bottom;
  const xAt = (i) => m.left + (tiers.length === 1 ? pw / 2 : (pw * i) / (tiers.length - 1));
  const yAt = (score10) => m.top + ph * (1 - score10 / 10);

  const root = svg("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    role: "img",
    "aria-label": "Score out of 10 by tier for each exported model. The leaderboard table below lists the same values.",
  });

  // Visible grid on 0–10 rubric scale + y ticks
  root.appendChild(svg("text", { x: m.left - 8, y: m.top - 10, class: "tick", "text-anchor": "end" }, "/10"));
  for (const v of [0, 2, 4, 6, 8, 10]) {
    root.appendChild(svg("line", { x1: m.left, x2: m.left + pw, y1: yAt(v), y2: yAt(v), class: v === 0 ? "axis-line" : "grid-line" }));
    root.appendChild(svg("text", { x: m.left - 8, y: yAt(v) + 4, class: "tick", "text-anchor": "end" }, String(v)));
  }
  tiers.forEach((t, i) => {
    root.appendChild(svg("line", { x1: xAt(i), x2: xAt(i), y1: m.top, y2: m.top + ph, class: "grid-line" }));
    const label = narrow ? `T${i + 1}` : t.short_label || t.title || t.id;
    root.appendChild(svg("text", { x: xAt(i), y: height - 14, class: "tick tick-x", "text-anchor": "middle" }, label));
  });

  // Pre-compute points per row and horizontally offset ties at the same tier so dots never hide each other
  const rowPts = visible.map((row) => {
    const style = colors.get(row.id);
    const pts = tiers.map((t, i) => {
      const c = row.cells[t.id];
      if (!c || c.reward === null) return null;
      const score10 = c.totalScore !== null ? c.totalScore : c.reward * 10;
      return { row, style, i, tier: t, cell: c, score10, x: xAt(i), y: yAt(score10) };
    });
    return { row, style, pts };
  });

  for (let i = 0; i < tiers.length; i += 1) {
    const byVal = new Map();
    for (const entry of rowPts) {
      const p = entry.pts[i];
      if (!p) continue;
      const bucket = Math.round(p.score10 * 10);
      if (!byVal.has(bucket)) byVal.set(bucket, []);
      byVal.get(bucket).push(p);
    }
    for (const group of byVal.values()) {
      if (group.length <= 1) continue;
      const step = 18;
      group.forEach((p, idx) => {
        p.x = xAt(i) + (idx - (group.length - 1) / 2) * step;
      });
    }
  }

  const tip = createTooltip(container);
  const endLabels = [];
  const valLabels = [];
  const pointLayer = svg("g");

  for (const { row, style, pts } of rowPts) {
    // Line segments only between consecutive tiers that both have runs (gaps stay gaps).
    for (let i = 0; i < pts.length - 1; i += 1) {
      if (pts[i] && pts[i + 1]) {
        root.appendChild(
          svg("line", {
            x1: pts[i].x,
            y1: pts[i].y,
            x2: pts[i + 1].x,
            y2: pts[i + 1].y,
            stroke: style.color,
            "stroke-width": 2.2,
            "stroke-linecap": "round",
            "stroke-dasharray": style.dashed ? "5 4" : null,
            class: "series-line",
          })
        );
      }
    }
    const present = pts.filter(Boolean);
    for (const p of present) {
      const scoreText = `${p.cell.totalScore ?? Math.round(p.score10)}/${p.cell.maxScore}`;
      const g = svg("g", { class: "point", tabindex: 0, role: "button", "aria-label": `${row.displayName}, ${p.tier.title}: ${scoreText}` });
      g.appendChild(svg("circle", { cx: p.x, cy: p.y, r: 12, class: "hit" }));
      g.appendChild(svg("circle", { cx: p.x, cy: p.y, r: 5, fill: style.color, class: "dot" }));
      const lines = [
        row.displayName,
        `${p.tier.title}`,
        `Score ${scoreText} (reward ${fmtReward(p.cell.reward)})`,
        `${EVIDENCE[p.cell.evidence]?.label || p.cell.evidence} · ${judgeLabel(p.cell.judge)}`,
        "Click to play this run",
      ];
      const show = () => tip.show(lines, p.x, p.y);
      g.addEventListener("pointerenter", show);
      g.addEventListener("focus", show);
      g.addEventListener("pointerleave", () => tip.hide());
      g.addEventListener("blur", () => tip.hide());
      g.addEventListener("click", () => onSelect?.(row.id, p.tier.id));
      g.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          onSelect?.(row.id, p.tier.id);
        }
      });
      pointLayer.appendChild(g);

      if (!style.calibration) {
        const ly = p.y < m.top + 16 ? p.y + 18 : p.y - 10;
        valLabels.push({ i: p.i, x: p.x, y: ly, dotY: p.y, text: String(p.cell.totalScore ?? Math.round(p.score10)), color: style.color });
      }
    }
    const last = present[present.length - 1];
    if (last) endLabels.push({ x: xAt(last.i), y: last.y, text: row.shortName, color: style.color });
  }
  root.appendChild(pointLayer);

  // Direct numeric labels with simple per-tier vertical collision resolution
  for (let i = 0; i < tiers.length; i += 1) {
    const labs = valLabels.filter((l) => l.i === i).sort((a, b) => a.y - b.y);
    for (let k = 1; k < labs.length; k += 1) {
      if (Math.abs(labs[k].x - labs[k - 1].x) < 16 && labs[k].y - labs[k - 1].y < 14) {
        labs[k].y = Math.max(labs[k].dotY + 18, labs[k - 1].y + 14);
      }
    }
    for (const lab of labs) {
      root.appendChild(svg("text", { x: lab.x, y: lab.y, fill: lab.color, class: "val-label", "text-anchor": "middle" }, lab.text));
    }
  }

  // Direct end labels; collisions resolved with leader lines rather than stacking blindly.
  endLabels.sort((a, b) => a.y - b.y);
  const minGap = 16;
  for (let i = 1; i < endLabels.length; i += 1) {
    const prev = endLabels[i - 1];
    const cur = endLabels[i];
    const prevY = prev.ly ?? prev.y;
    if (Math.abs(cur.x - prev.x) < 1 && cur.y - prevY < minGap) cur.ly = prevY + minGap;
  }
  for (const lab of endLabels) {
    const ly = lab.ly ?? lab.y;
    const lx = lab.x + 16;
    if (Math.abs(ly - lab.y) > 1) {
      root.appendChild(svg("line", { x1: lab.x + 7, y1: lab.y, x2: lx - 3, y2: ly, class: "leader" }));
    }
    root.appendChild(svg("text", { x: lx, y: ly + 4, fill: lab.color, class: "end-label" }, lab.text));
  }

  container.appendChild(root);
  return { visibleCount: visible.length };
}

// Legend (identity is never color-alone: solid/dashed keys + names).
export function renderSlopeLegend(container, rows, showCalibration) {
  clear(container);
  const colors = seriesColors(rows);
  for (const row of rows) {
    const style = colors.get(row.id);
    if (style.calibration && !showCalibration) continue;
    const item = el("span", "legend-item");
    const key = svg("svg", { width: 22, height: 10, "aria-hidden": "true" });
    key.appendChild(
      svg("line", { x1: 1, y1: 5, x2: 21, y2: 5, stroke: style.color, "stroke-width": 2, "stroke-linecap": "round", "stroke-dasharray": style.dashed ? "5 4" : null })
    );
    item.appendChild(key);
    item.appendChild(el("span", "", row.shortName));
    container.appendChild(item);
  }
}

const OUTCOMES = [
  { id: "prefilter", label: "Rejected before judging", tone: "critical" },
  { id: "collision", label: "Heavy/severe collision", tone: "fail" },
  { id: "telekinesis", label: "Parts move without contact", tone: "warn" },
  { id: "incomplete", label: "Incomplete grip or mechanics", tone: "warn" },
  { id: "clean", label: "Judged, no hard failure", tone: "pass" },
];

export function renderOutcomes(container, rows, tiers, config) {
  clear(container);
  const hasRealRuns = rows.some((r) => r.evidence === "verified" || r.evidence === "provisional");
  const visibleRows = hasRealRuns ? rows.filter((r) => r.evidence === "verified" || r.evidence === "provisional") : rows;
  const buckets = new Map(OUTCOMES.map((o) => [o.id, []]));
  let totalRuns = 0;
  for (const row of visibleRows) {
    for (const t of tiers) {
      const c = row.cells[t.id];
      if (!c) continue;
      totalRuns += 1;
      buckets.get(runOutcome(c, config)).push(`${row.shortName} · T${tiers.indexOf(t) + 1}`);
    }
  }
  const sub = document.getElementById("chart-outcomes-sub");
  if (sub) {
    sub.textContent = hasRealRuns
      ? `Out of ${totalRuns} real AI runs (synthetic demos excluded).`
      : `Out of ${totalRuns} exported runs.`;
  }
  const max = Math.max(1, totalRuns);
  const tip = createTooltip(container);
  const list = el("div", "outcome-list");
  for (const o of OUTCOMES) {
    const runs = buckets.get(o.id);
    const row = el("div", runs.length ? "outcome-row" : "outcome-row is-empty");
    row.tabIndex = 0;
    row.appendChild(el("span", "outcome-label", o.label));
    const track = el("span", "outcome-track");
    const bar = el("span", `outcome-bar tone-${o.tone}`);
    bar.style.width = runs.length ? `${Math.max(4, (runs.length / max) * 100)}%` : "0";
    track.appendChild(bar);
    track.appendChild(el("span", "outcome-value", `${runs.length}/${totalRuns}`));
    row.appendChild(track);
    if (runs.length) {
      row.appendChild(el("span", "outcome-runs", runs.join(", ")));
    }
    const show = () => {
      const rect = row.getBoundingClientRect();
      const host = container.getBoundingClientRect();
      tip.show([o.label, ...(runs.length ? runs : ["No runs"])], rect.left - host.left + rect.width / 2, rect.top - host.top);
    };
    row.addEventListener("pointerenter", show);
    row.addEventListener("focus", show);
    row.addEventListener("pointerleave", () => tip.hide());
    row.addEventListener("blur", () => tip.hide());
    list.appendChild(row);
  }
  container.appendChild(list);
}
