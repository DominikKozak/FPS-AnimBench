// Per-frame problems of one run, for the timeline lanes, the HUD chip and "next problem".
// Everything comes from judge_report.json -> notes: the grader lists the frames of each problem.

import { NOTE_KINDS } from "./verdicts.js";

const MIN_LOSS = 0.03; // the Summary panel leaves out the same tiny losses

export function frameIssues(telemetry, judgeReport) {
  const depth = new Map((telemetry?.frames || []).map((f) => [Number(f.frame), clipDepthMm(f)]));
  const out = new Map();
  for (const note of judgeReport?.notes || []) {
    if (note.loss < MIN_LOSS) continue;
    for (const n of note.frames || []) {
      if (!out.has(n)) out.set(n, { frame: n, depth: depth.get(n) || 0, clip: false, contacts: [] });
      if (note.kind === "clipping") out.get(n).clip = true;
      else if (!out.get(n).contacts.includes(note.kind)) out.get(n).contacts.push(note.kind);
    }
  }
  return out;
}

// Same rule as clip_depth_mm in tests/grade.py: skin of two hands may press 2 mm into each other.
export function clipDepthMm(frame) {
  const c = frame?.collisions || {};
  const mm = (key) => Number(c[key] || 0) * 1000;
  return Math.max(0, mm("hand_weapon_depth_m"), mm("sweep_depth_m"), mm("hands_depth_m") - 2, mm("mag_depth_m"));
}

const hud = (kind) => NOTE_KINDS[kind]?.hud || "Problem";

export function describeIssue(issue) {
  return [issue.clip ? `Hand clips · ${Math.max(1, Math.round(issue.depth))} mm deep` : null, ...issue.contacts.map(hud)].filter(Boolean).join(" + ");
}

// First frame of every stretch of problems.
export function problemStarts(issues, firstFrame, lastFrame) {
  const starts = [];
  for (let n = firstFrame; n <= lastFrame; n += 1) if (issues.has(n) && (n === firstFrame || !issues.has(n - 1))) starts.push(n);
  return starts;
}

// Compact legend rows: [{ tone, text, frame }]. `frame` is where a click should jump.
export function issueSummary(issues, firstFrame, lastFrame) {
  const list = [...issues.values()].filter((i) => i.frame >= firstFrame && i.frame <= lastFrame).sort((a, b) => a.frame - b.frame);
  const count = (n) => `${n} frame${n === 1 ? "" : "s"}`;
  const rows = [];
  const clips = list.filter((i) => i.clip);
  if (clips.length) {
    const worst = clips.reduce((a, b) => (b.depth > a.depth ? b : a));
    rows.push({ tone: "clip", text: `Hand clips: ${count(clips.length)}, worst F${worst.frame}`, frame: worst.frame });
  }
  const kinds = new Map();
  for (const i of list) for (const k of i.contacts) kinds.set(k, [...(kinds.get(k) || []), i.frame]);
  for (const [kind, frames] of kinds) rows.push({ tone: "contact", text: `${hud(kind)}: ${count(frames.length)}`, frame: frames[0] });
  return rows;
}
