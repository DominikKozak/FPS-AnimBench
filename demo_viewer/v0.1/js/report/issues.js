// Per-frame problems of one run, for the timeline lanes, the HUD chip and "next problem".
// Collisions come from telemetry.json, contact problems from judge_report.contact_integrity.frames.

import { CONTACT_KINDS } from "./verdicts.js";

export function frameIssues(telemetry, judgeReport, rules) {
  const cfg = rules?.collision_severity || {};
  const minor = Number(cfg.minor_max_polys ?? 30);
  const depthMax = Number(cfg.graze_max_depth_mm ?? 10);
  const contactAt = new Map();
  for (const [kind, frames] of Object.entries(judgeReport?.contact_integrity?.frames || {})) {
    for (const n of frames) {
      if (!contactAt.has(Number(n))) contactAt.set(Number(n), []);
      contactAt.get(Number(n)).push(kind);
    }
  }
  const out = new Map();
  for (const f of telemetry?.frames || []) {
    const n = Number(f.frame);
    const polys = Number(f.collisions?.total_colliding_polygons ?? 0);
    const depth = Math.max(Number(f.collisions?.hand_weapon_depth_m ?? 0), Number(f.collisions?.sweep_depth_m ?? 0)) * 1000;
    const clip = polys > minor || depth > depthMax ? "fail" : polys > 0 ? "graze" : null;
    const contacts = contactAt.get(n) || [];
    if (clip || contacts.length) out.set(n, { frame: n, polys, depth, clip, contacts });
  }
  return out;
}

export function describeIssue(issue) {
  const parts = [];
  if (issue.clip === "fail") parts.push(issue.polys ? `Hand clips weapon · ${issue.polys} polygons` : `Hand passes through · ${issue.depth.toFixed(0)} mm deep`);
  for (const kind of issue.contacts) parts.push(CONTACT_KINDS[kind]?.hud || "Contact problem");
  if (!parts.length && issue.clip === "graze") parts.push(`Light graze · ${issue.polys} polygons`);
  return parts.join(" + ");
}

// First frame of every stretch of real problems (a light graze is not one).
export function problemStarts(issues, firstFrame, lastFrame) {
  const isBad = (n) => {
    const it = issues.get(n);
    return Boolean(it && (it.clip === "fail" || it.contacts.length));
  };
  const starts = [];
  for (let n = firstFrame; n <= lastFrame; n += 1) if (isBad(n) && (n === firstFrame || !isBad(n - 1))) starts.push(n);
  return starts;
}

// Compact legend rows: [{ tone, text, frame }], worst first. `frame` is where a click should jump.
export function issueSummary(issues, firstFrame, lastFrame) {
  const list = [...issues.values()].filter((i) => i.frame >= firstFrame && i.frame <= lastFrame);
  const rows = [];
  const clips = list.filter((i) => i.clip === "fail");
  const grazes = list.filter((i) => i.clip === "graze");
  const worst = (arr) => arr.reduce((a, b) => (b.polys > a.polys || (b.polys === a.polys && b.depth > a.depth) ? b : a));
  const count = (n) => `${n} frame${n === 1 ? "" : "s"}`;
  if (clips.length) rows.push({ tone: "clip", text: `Hand clips weapon: ${count(clips.length)}, worst F${worst(clips).frame}`, frame: worst(clips).frame });
  const kinds = new Map();
  for (const i of list) for (const k of i.contacts) kinds.set(k, [...(kinds.get(k) || []), i.frame]);
  for (const [kind, frames] of kinds) {
    rows.push({ tone: "contact", text: `${CONTACT_KINDS[kind]?.hud || "Contact problem"}: ${count(frames.length)}`, frame: frames[0] });
  }
  if (grazes.length) rows.push({ tone: "graze", text: `Light graze: ${count(grazes.length)}`, frame: worst(grazes).frame });
  return rows;
}
