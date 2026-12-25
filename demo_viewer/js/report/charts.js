// Two hand-built charts (no chart library), each answering one question:
//   renderRanking   where each model loses points
//   renderBreakdown when in the animation the hand is inside the weapon, one strip per attempt
// Colors come from CSS custom properties in report.css.

import { clear, el, fmtScore, svg } from "./dom.js";
import { isAiRow, loadRunDetails, runOutcome, unscoredReason } from "./data.js";
import { clipDepthMm } from "./issues.js";

const REASONS = {
  unfinished: "not finished",
  mechanics: "not finished",
  contacts: "weak grip on the parts",
  collisions: "a hand clips",
  anatomy: "a wrist bends too far",
  readability: "jerky or unsettled motion",
  timeout: "ran out of time",
  prefilter: "rejected, broke a scene rule",
};

function shortTitle(tier) {
  return (tier.title || tier.id).replace(/^Tier \d+:\s*/, "");
}

// Only rows with every task: a model that skipped the hard ones must not lead.
export function rankedRows(rows) {
  return rows.filter((r) => isAiRow(r) && r.rank !== null && r.mean !== null).sort((a, b) => b.mean - a.mean);
}

// The most common failure on the row's weakest task, in plain words.
function lossReason(row, tiers) {
  const scored = tiers.filter((t) => !t.private && row.scores[t.id]); // why a private task went wrong stays private
  if (!scored.length) return null;
  const weakest = scored.reduce((a, t) => (row.scores[t.id].mean < row.scores[a.id].mean ? t : a));
  const cells = row.attempts.map((r) => r.cells[weakest.id]).filter(Boolean);
  const counts = new Map();
  for (const cell of cells) {
    const outcome = runOutcome(cell);
    if (REASONS[outcome]) counts.set(outcome, (counts.get(outcome) || 0) + 1);
  }
  const top = [...counts].sort((a, b) => b[1] - a[1])[0];
  if (!top) return null;
  return `${shortTitle(weakest)}: ${REASONS[top[0]]}${cells.length > 1 ? ` (${top[1]} of ${cells.length})` : ""}`;
}

// opts: { rows, tiers, onSelect(modelId, tierId) }
export function renderRanking(container, { rows, tiers, onSelect }) {
  clear(container);
  const legend = el("div", "rank-legend");
  tiers.forEach((tier, i) => {
    const item = el("span", "rank-legend-item");
    item.appendChild(el("i", `rank-key seg-${(i % 8) + 1}`));
    item.appendChild(el("span", "", shortTitle(tier)));
    legend.appendChild(item);
  });
  container.appendChild(legend);

  const list = el("ol", "rank-list");
  for (const row of rankedRows(rows)) {
    const item = el("li", "rank-row");
    const name = el("div", "rank-name");
    name.appendChild(el("strong", "", row.shortLabel));
    name.appendChild(el("span", "", row.attempts.length > 1 ? `average of ${row.attempts.length} attempts` : "single attempt"));
    item.appendChild(name);

    const track = el("div", "rank-track");
    tiers.forEach((tier, i) => {
      const score = row.scores[tier.id];
      const attempt = row.attempts.find((r) => r.cells[tier.id]);
      if (!score || !attempt || score.mean <= 0) return;
      const seg = el(tier.private ? "span" : "button", `rank-seg seg-${(i % 8) + 1}`, fmtScore(score.mean));
      seg.style.width = `${(score.mean / (tiers.length * 10)) * 100}%`;
      const label = `${row.fullLabel}, ${shortTitle(tier)}: ${fmtScore(score.mean)} out of 10.${tier.private ? "" : " Play this run."}`;
      seg.title = label;
      track.appendChild(seg);
      if (tier.private) return;
      seg.type = "button";
      seg.setAttribute("aria-label", label);
      seg.addEventListener("click", () => onSelect(attempt.id, tier.id));
    });
    item.appendChild(track);
    item.appendChild(el("strong", "rank-total num", (row.mean * 10).toFixed(1)));
    const reason = lossReason(row, tiers);
    if (reason) item.appendChild(el("p", "rank-reason", reason));
    list.appendChild(item);
  }
  container.appendChild(list);
}

// ---------- Breakdown strips ----------

// Depth bands in millimetres; the colors are --depth-0 … --depth-3 in report.css.
const DEPTH_BANDS = [3, 6, 10]; // up to 3 mm is free, 10 mm is a full fault (task_src/common/limits.json)

function depthBand(mm) {
  if (mm <= DEPTH_BANDS[0]) return 0;
  return mm < DEPTH_BANDS[1] ? 1 : mm < DEPTH_BANDS[2] ? 2 : 3;
}

function strip(frames, onFrame) {
  const total = frames.length;
  const root = svg("svg", { viewBox: `0 0 ${total} 1`, preserveAspectRatio: "none", class: "strip-svg", "aria-hidden": "true" });
  let start = 0;
  for (let i = 1; i <= total; i += 1) {
    if (i < total && depthBand(frames[i].mm) === depthBand(frames[start].mm)) continue;
    root.appendChild(svg("rect", { x: start, y: 0, width: i - start, height: 1, class: `depth-${depthBand(frames[start].mm)}` }));
    start = i;
  }
  const btn = el("button", "strip");
  btn.type = "button";
  btn.appendChild(root);
  const frameAt = (ev) => {
    const box = btn.getBoundingClientRect();
    return frames[Math.max(0, Math.min(total - 1, Math.floor(((ev.clientX - box.left) / box.width) * total)))];
  };
  btn.addEventListener("pointermove", (ev) => {
    const f = frameAt(ev);
    btn.title = `Frame ${f.frame}: ${depthBand(f.mm) ? `clips ${Math.round(f.mm)} mm deep` : "clean"}`;
  });
  // Keyboard activation has no pointer position, so it opens the deepest frame.
  btn.addEventListener("click", (ev) => onFrame(ev.detail === 0 ? frames.reduce((a, f) => (f.mm > a.mm ? f : a)) : frameAt(ev)));
  return btn;
}

// opts: { rows, tier, onSelect(modelId, tierId, frame) }
export async function renderBreakdown(container, { rows, tier, onSelect }) {
  const ranked = rankedRows(rows);
  const runs = ranked.flatMap((row) => row.attempts.filter((r) => r.cells[tier.id]).map((r) => ({ row, attempt: r, cell: r.cells[tier.id] })));
  const details = await Promise.all(runs.map((r) => loadRunDetails(r.attempt.id, tier.id, r.cell.run).catch(() => null)));
  clear(container);

  const legend = el("div", "rank-legend");
  ["Clean", "3–6 mm deep", "6–10 mm", "over 10 mm"].forEach((text, i) => {
    const item = el("span", "rank-legend-item");
    item.appendChild(el("i", `rank-key depth-key-${i}`));
    item.appendChild(el("span", "", text));
    legend.appendChild(item);
  });
  container.appendChild(legend);

  const list = el("div", "strip-list");
  for (const row of ranked) {
    const mine = runs.map((r, i) => ({ ...r, telemetry: details[i]?.telemetry })).filter((r) => r.row === row);
    if (!mine.length) continue;
    const group = el("div", "strip-group");
    group.appendChild(el("strong", "strip-name", row.shortLabel));
    const lanes = el("div", "strip-lanes");
    for (const { attempt, cell, telemetry } of mine) {
      const lane = el("div", "strip-lane");
      const frames = (telemetry?.frames || []).map((f) => ({ frame: f.frame, mm: clipDepthMm(f) }));
      if (cell.timedOut || frames.length < tier.frame_count) {
        // Nothing usable was handed in: an empty lane must not look like a clean one.
        lane.appendChild(el("div", "strip strip-empty", cell.timedOut ? "Ran out of time, no animation saved" : "No animation to show"));
        lane.appendChild(el("span", "strip-count num", "—"));
      } else {
        const clean = frames.filter((f) => !depthBand(f.mm)).length;
        const btn = strip(frames, (f) => onSelect(attempt.id, tier.id, f.frame));
        const rejected = unscoredReason(cell) ? ", rejected" : "";
        btn.setAttribute("aria-label", `${row.fullLabel}, attempt ${attempt.attempt}${rejected}: ${clean} of ${frames.length} frames clean. Open the deepest clipping frame.`);
        lane.appendChild(btn);
        lane.appendChild(el("span", "strip-count num", `${clean} of ${frames.length}`));
      }
      lanes.appendChild(lane);
    }
    group.appendChild(lanes);
    list.appendChild(group);
  }
  const axis = el("div", "strip-axis num");
  for (const text of ["Start", "Middle", "End"]) axis.appendChild(el("span", "", text));
  list.appendChild(axis);
  container.appendChild(list);
}
