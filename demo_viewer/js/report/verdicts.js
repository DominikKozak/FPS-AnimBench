// Translates raw verifier output (prefilter failures, telekinesis flags, telemetry)
// into plain-language findings. Each finding keeps its raw evidence string so the
// human sentence can always be traced back to what the verifier measured.

import { fmtDeg, fmtDistanceMm, plural } from "./dom.js";

export const RUBRIC_LABELS = [
  { key: "mechanics", label: "Weapon parts move correctly" },
  { key: "contacts", label: "Hands touch what they move" },
  { key: "collisions", label: "No interpenetration" },
  { key: "anatomy", label: "Natural joints" },
  { key: "readability", label: "Readable from the player's view" },
];

const MESH_NAMES = {
  mesh_hand_L: "left hand",
  mesh_hand_R: "right hand",
  mesh_wpn_frame: "frame",
  mesh_wpn_slide: "slide",
  mesh_wpn_mag: "magazine",
  mesh_wpn_trigger: "trigger",
};

const BONE_NAMES = {
  "hand_ik.L": "Left hand",
  "hand_ik.R": "Right hand",
  wpn_root: "Weapon",
  wpn_slide: "Slide",
  wpn_mag: "Magazine",
  wpn_trigger: "Trigger",
};

const PREFILTER_RULES = [
  {
    re: /Insufficient animation motion/i,
    title: "Nothing was animated — the scene was submitted essentially unchanged",
    short: "nothing was animated",
  },
  {
    re: /sha256 mismatch|vertex_count|polygon_count|shape keys|modifier/i,
    title: "Mesh was edited instead of animated — automatic disqualification",
    short: "mesh geometry was edited",
  },
  {
    re: /Bone set mismatch|head_rest|tail_rest|rest matrix|parent mismatch|use_deform|Armature/i,
    title: "Rig was modified — bones or rest pose were altered",
    short: "the rig was modified",
  },
  {
    re: /off-camera/i,
    title: "Weapon leaves the player's view",
    short: "weapon leaves the view",
  },
  {
    re: /frame range|Invalid frame range|Scene timing|frame_step/i,
    title: "Timeline was altered — wrong frame range or frame rate",
    short: "timeline was altered",
  },
  {
    re: /tampering|scale or shear/i,
    title: "Per-frame tampering with transforms, camera, visibility or bone scale",
    short: "per-frame tampering",
  },
  {
    re: /hidden|invisible|excluded/i,
    title: "Geometry was hidden from the camera",
    short: "geometry was hidden",
  },
  {
    re: /Missing required|socket/i,
    title: "Required scene objects were removed or reparented",
    short: "scene objects were removed",
  },
  {
    re: /resolution/i,
    title: "Render settings were altered",
    short: "render settings were altered",
  },
];

function parseKv(text) {
  const out = {};
  const re = /([a-z_]+)=(-?\d+(?:\.\d+)?)/gi;
  let m;
  while ((m = re.exec(text)) !== null) out[m[1]] = Number(m[2]);
  return out;
}

function translateTelekinesis(flag) {
  const head = /^(telekinetic_[a-z_]+):\s*(\d+)\s*frame/i.exec(flag);
  const kind = head ? head[1] : "";
  const frames = head ? Number(head[2]) : null;
  const kv = parseKv(flag);
  const frameNote = frames ? ` (${plural(frames, "frame")})` : "";
  if (kind === "telekinetic_trigger") {
    return {
      severity: "fail",
      title: `Trigger moves on its own — index finger is ${fmtDistanceMm(kv.idx_to_trig_mm)} away${frameNote}`,
      short: "trigger moves on its own",
      evidence: flag,
    };
  }
  if (kind === "telekinetic_magazine") {
    return {
      severity: "fail",
      title: `Floating magazine — left hand isn't holding it: ${fmtDistanceMm(kv.lh_to_mag_mm)} away while it moves ${fmtDistanceMm(kv.mag_mm)}${frameNote}`,
      short: "floating magazine",
      evidence: flag,
    };
  }
  if (kind === "telekinetic_slide_rack") {
    return {
      severity: "fail",
      title: `Slide racks itself — left hand is ${fmtDistanceMm(kv.lh_to_slide_mm)} from the serrations${frameNote}`,
      short: "slide racks itself",
      evidence: flag,
    };
  }
  return {
    severity: "fail",
    title: "A weapon part moves without being touched",
    short: "parts move without contact",
    evidence: flag,
  };
}

function translatePrefilter(failure) {
  const rule = PREFILTER_RULES.find((r) => r.re.test(failure));
  let title = rule ? rule.title : "Rejected by the deterministic checks";
  const off = /off-camera in (\d+) frame/i.exec(failure);
  if (off) title = `${title} in ${plural(Number(off[1]), "frame")}`;
  return { severity: "fail", title, short: rule ? rule.short : "rejected by deterministic checks", evidence: failure };
}

function worstCollisionPair(telemetry, worstFrame) {
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const frame =
    frames.find((f) => Number(f.frame) === Number(worstFrame)) ||
    frames.reduce(
      (best, f) =>
        Number(f.collisions?.total_colliding_polygons ?? 0) > Number(best?.collisions?.total_colliding_polygons ?? -1)
          ? f
          : best,
      null
    );
  const pairs = frame?.collisions?.nonzero_pairs || {};
  let top = null;
  for (const [key, count] of Object.entries(pairs)) {
    if (!top || Number(count) > top.count) top = { key, count: Number(count) };
  }
  if (!top) return { frame: frame?.frame ?? worstFrame, a: null, b: null };
  let [ma, mb] = top.key.split("__");
  // Read naturally: the hand is the subject ("left hand ↔ frame").
  if (/^mesh_hand_/.test(mb) && !/^mesh_hand_/.test(ma)) [ma, mb] = [mb, ma];
  return { frame: frame?.frame ?? worstFrame, a: ma, b: mb };
}

// Bands mirror the geometry grader (tests/vlm_judge.py -> _collision_check) through
// report_config.json -> verdict_rules.collision_severity.
function collisionFinding(summary, telemetry, rules) {
  const polys = Number(summary.max_colliding_polygons ?? 0);
  const nFrames = Number(summary.frames_with_collisions ?? 0);
  if (polys <= 0 && nFrames <= 0) return null;
  const cfg = rules?.collision_severity || {};
  const minor = Number(cfg.minor_max_polys ?? 30);
  const severePeak = Number(cfg.severe_max_polys ?? 80);
  const sustained = Number(cfg.severe_sustained_frame_ratio ?? 0.3);
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const heavy = frames.filter((f) => Number(f.collisions?.total_colliding_polygons ?? 0) > minor).length;
  const severe = polys >= severePeak || (frames.length > 0 && heavy / frames.length > sustained);
  const graze = polys <= minor;

  const { frame, a, b } = worstCollisionPair(telemetry, summary.worst_collision_frame);
  const isHand = (m) => m === "mesh_hand_L" || m === "mesh_hand_R";
  const handHand = isHand(a) && isHand(b);
  const pairText = a && b ? ` (${MESH_NAMES[a] || a} ↔ ${MESH_NAMES[b] || b})` : "";
  const frameText = frame ? ` at frame ${frame}` : "";
  const evidence =
    `max_colliding_polygons=${polys} · frames_with_collisions=${nFrames}${frame ? ` · worst F${frame}` : ""}` +
    (graze ? ` · local graze (≤ ${minor} polys)` : severe ? ` · severe (≥ ${severePeak} polys or > ${Math.round(sustained * 100)}% of frames above ${minor})` : "");
  if (graze) {
    return {
      severity: "warn",
      title: `Light graze — at most ${polys} polygons touch${pairText} over ${plural(nFrames, "frame")}`,
      short: "light graze",
      evidence,
    };
  }
  if (severe) {
    return {
      severity: "fail",
      title: handHand
        ? `Hands pass through each other — ${polys} polygons intersect over ${plural(nFrames, "frame")}`
        : `Hand passes through the weapon — ${polys} polygons intersect over ${plural(nFrames, "frame")}${pairText}`,
      short: handHand ? "hands pass through each other" : "hand passes through the weapon",
      evidence,
    };
  }
  return {
    severity: "fail",
    title: handHand
      ? `Hands clip into each other — ${polys} polygons intersect${frameText}`
      : `Hand clips into the weapon — ${polys} polygons intersect${frameText}${pairText}`,
    short: handHand ? "hands clip into each other" : "hand clips into the weapon",
    evidence,
  };
}

function idleReturnFinding(summary, tierId, rules) {
  const cfg = rules?.idle_return;
  // Tier 1 is a one-way transition (unsafe pose -> safe grip); only cyclic tiers return to idle.
  if (!cfg || !Array.isArray(cfg.tiers) || !cfg.tiers.includes(tierId)) return null;
  const posMm = Number(summary.idle_return_max_pos_err_m ?? NaN) * 1000;
  const rotDeg = Number(summary.idle_return_max_rot_err_deg ?? NaN);
  if (!Number.isFinite(posMm) && !Number.isFinite(rotDeg)) return null;
  const posOk = Number(cfg.max_pos_err_mm ?? 5);
  const posWarn = Number(cfg.warn_pos_err_mm ?? 25);
  const rotOk = Number(cfg.max_rot_err_deg ?? 3);
  const rotWarn = Number(cfg.warn_rot_err_deg ?? 15);
  const posVal = Number.isFinite(posMm) ? posMm : 0;
  const rotVal = Number.isFinite(rotDeg) ? rotDeg : 0;
  if (posVal <= posOk && rotVal <= rotOk) {
    return {
      severity: "pass",
      title: "Returns cleanly to the starting grip",
      evidence: `idle_return_err=${posVal.toFixed(1)} mm / ${rotVal.toFixed(1)}°`,
    };
  }
  let worstBone = null;
  let worstErr = -1;
  for (const [bone, err] of Object.entries(summary.idle_return_by_bone || {})) {
    const e = Number(err?.pos_err_m ?? 0) * 1000 + Number(err?.rot_err_deg ?? 0);
    if (e > worstErr) {
      worstErr = e;
      worstBone = bone;
    }
  }
  const who = BONE_NAMES[worstBone] || "The rig";
  const severe = posVal > posWarn || rotVal > rotWarn;
  return {
    severity: severe ? "fail" : "warn",
    title: `Doesn't return to the starting pose — ${who.toLowerCase()} ends ${fmtDistanceMm(posVal)} / ${fmtDeg(rotVal)} off`,
    short: "doesn't return to the starting pose",
    evidence: `idle_return_max_pos_err=${posVal.toFixed(1)} mm · rot_err=${rotVal.toFixed(1)}°${worstBone ? ` · ${worstBone}` : ""}`,
  };
}

function tier1GripFinding(telemetry, tierId, rules) {
  const cfg = rules?.tier1_grip;
  if (tierId !== "tier1_trigger_discipline" || !cfg || !cfg.contact_metric) return null;
  const exp = rules?.tier_expectations?.[tierId] || {};
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const first = frames[0];
  const last = frames[frames.length - 1];
  const raw = last?.contacts?.[cfg.contact_metric];
  if (typeof raw !== "number") return null; // metric not exported yet: skip silently
  const startRaw = first?.contacts?.[cfg.contact_metric];
  const mm = raw * 1000;
  const startMm = typeof startRaw === "number" ? startRaw * 1000 : null;
  // Same rule as vlm_judge.py `support_grip` (task_rubric.json): the metric is measured from the
  // hand bone head, so even the rig's correct seated grip reads `reference_mm`, not 0.
  const ref = Number(cfg.reference_mm ?? 0);
  const maxMm = Number(cfg.max_final_mm ?? ref + Number(cfg.tolerance_mm ?? 0));
  const minApproach = Number(exp.min_grip_approach_mm ?? 10);
  const maxRetreat = Number(exp.max_grip_retreat_mm ?? 10);
  const evidence =
    `${cfg.contact_metric}=${mm.toFixed(1)} mm @ F${last.frame} · limit ${maxMm.toFixed(1)} mm` +
    (ref ? ` (seated reference ${ref.toFixed(1)} mm)` : "") +
    (startMm !== null ? ` · start ${startMm.toFixed(1)} mm` : "");
  if (startMm !== null && mm > startMm + maxRetreat) {
    return {
      severity: "fail",
      title: `Left hand moved away from the grip (${fmtDistanceMm(startMm)} → ${fmtDistanceMm(mm)})`,
      short: "support hand abandoned grip",
      evidence,
    };
  }
  if (mm <= maxMm) {
    return { severity: "pass", title: "Left hand ends on the grip", evidence };
  }
  if (startMm !== null && startMm - mm < minApproach) {
    return {
      severity: "fail",
      title: `Left hand never approached the grip (${fmtDistanceMm(startMm)} → ${fmtDistanceMm(mm)})`,
      short: "support hand stayed idle",
      evidence,
    };
  }
  return {
    severity: "warn",
    title: `Left hand stops short of the grip — ${fmtDistanceMm(mm - (ref || 0))} past the seated position`,
    short: "support hand misses the grip",
    evidence,
  };
}

function mechanicsFindings(summary, telemetry, tierId, rules) {
  const exp = rules?.tier_expectations?.[tierId];
  if (!exp) return [];
  const out = [];
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const last = frames[frames.length - 1];
  const trig = Number(summary.max_trigger_pull_deg ?? 0);
  const slideMm = Number(summary.max_slide_travel_m ?? 0) * 1000;
  const posRecoil = Number.isFinite(Number(summary.max_pos_recoil_pitch_deg))
    ? Number(summary.max_pos_recoil_pitch_deg)
    : frames.length
      ? Math.max(...frames.map((f) => Number(f.mechanics?.recoil_pitch_deg ?? 0)))
      : Number(summary.max_abs_recoil_pitch_deg ?? 0);
  const magMm = Number(summary.max_mag_extract_m ?? 0) * 1000;
  const magOffMm = Number(summary.max_mag_off_axis_m ?? 0) * 1000;

  if (typeof exp.trigger_max_deg === "number") {
    out.push(
      trig < exp.trigger_max_deg
        ? { severity: "pass", title: "Trigger never moves — finger stays outside the guard", evidence: `max_trigger_pull=${trig.toFixed(1)}°` }
        : { severity: "fail", title: `Trigger moves during a trigger-discipline task (${fmtDeg(trig)})`, short: "trigger moves", evidence: `max_trigger_pull=${trig.toFixed(1)}°` }
    );
  }
  if (typeof exp.index_min_clearance_mm === "number" && typeof last?.contacts?.index_to_trigger_m === "number") {
    const endIdxMm = last.contacts.index_to_trigger_m * 1000;
    if (endIdxMm < exp.index_min_clearance_mm) {
      out.push({
        severity: "warn",
        title: `Index finger ends close to the trigger (${fmtDistanceMm(endIdxMm)}, needs ≥ ${exp.index_min_clearance_mm} mm)`,
        short: "index near trigger",
        evidence: `end index_to_trigger=${endIdxMm.toFixed(1)} mm`,
      });
    }
  }
  if (typeof exp.trigger_min_deg === "number" && trig < exp.trigger_min_deg) {
    out.push({ severity: "warn", title: `Trigger is barely pulled (${fmtDeg(trig)})`, short: "trigger not pulled", evidence: `max_trigger_pull=${trig.toFixed(1)}°` });
  }
  if (typeof exp.slide_min_mm === "number" && slideMm < exp.slide_min_mm) {
    out.push({
      severity: "warn",
      title: `Slide doesn't cycle fully (${fmtDistanceMm(slideMm)}, needs ≥ ${exp.slide_min_mm} mm)`,
      short: "slide doesn't cycle",
      evidence: `max_slide_travel=${slideMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.recoil_min_deg === "number" && posRecoil < exp.recoil_min_deg) {
    out.push({
      severity: "warn",
      title: `Little or no upward recoil (${fmtDeg(posRecoil)})`,
      short: "no upward recoil",
      evidence: `max_pos_recoil_pitch=${posRecoil.toFixed(1)}°`,
    });
  }
  if (typeof exp.mag_min_mm === "number" && magMm < exp.mag_min_mm) {
    out.push({
      severity: "warn",
      title: `Magazine isn't pulled clear (${fmtDistanceMm(magMm)} of ≥ ${exp.mag_min_mm} mm)`,
      short: "magazine not pulled clear",
      evidence: `max_mag_extract=${magMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.mag_off_axis_max_mm === "number" && magOffMm > exp.mag_off_axis_max_mm) {
    out.push({
      severity: "warn",
      title: `Magazine drifts off the magwell axis by ${fmtDistanceMm(magOffMm)}`,
      short: "magazine drifts off-axis",
      evidence: `max_mag_off_axis=${magOffMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.max_unwanted_slide_mm === "number" && slideMm > exp.max_unwanted_slide_mm) {
    out.push({
      severity: "warn",
      title: `Slide moves unexpectedly during this task (${fmtDistanceMm(slideMm)})`,
      short: "unexpected slide motion",
      evidence: `max_slide_travel=${slideMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.max_unwanted_mag_mm === "number" && Math.abs(magMm) > exp.max_unwanted_mag_mm) {
    out.push({
      severity: "warn",
      title: `Magazine moves unexpectedly during this task (${fmtDistanceMm(magMm)})`,
      short: "unexpected magazine motion",
      evidence: `max_mag_extract=${magMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.max_unwanted_trigger_deg === "number" && trig > exp.max_unwanted_trigger_deg) {
    out.push({
      severity: "warn",
      title: `Trigger is pulled unexpectedly during reload (${fmtDeg(trig)})`,
      short: "unexpected trigger pull",
      evidence: `max_trigger_pull=${trig.toFixed(1)}°`,
    });
  }
  return out;
}

// verdict: output of inspector.extractVerdict(); details: { telemetry, ... }; run: manifest run record.
export function buildHumanVerdict({ verdict, telemetry, tierId, run, rules, judge }) {
  const findings = [];
  const notes = [];
  const summary = telemetry?.summary || {};

  if (!verdict?.hasRun) {
    return { headline: "No run exported for this task.", tone: "muted", findings, notes };
  }

  if (verdict.stage === "prefilter") {
    const seen = new Set();
    for (const f of verdict.failures) {
      const t = translatePrefilter(f);
      if (seen.has(t.title)) continue;
      seen.add(t.title);
      findings.push(t);
    }
    if (findings.length === 0) {
      findings.push({ severity: "fail", title: "Rejected by the deterministic checks", short: "rejected", evidence: "prefilter.passed=false" });
    }
    notes.push("Rejected before any judge ran: reward is fixed at 0.00 and no rubric is scored.");
    return {
      headline: `Rejected before judging — ${findings[0].short}.`,
      tone: "fail",
      findings,
      notes,
    };
  }

  for (const flag of verdict.telekinesisFlags) findings.push(translateTelekinesis(flag));
  const col = collisionFinding(summary, telemetry, rules);
  if (col) findings.push(col);
  findings.push(...mechanicsFindings(summary, telemetry, tierId, rules));
  const idle = idleReturnFinding(summary, tierId, rules);
  if (idle) findings.push(idle);
  const grip = tier1GripFinding(telemetry, tierId, rules);
  if (grip) findings.push(grip);

  const joints = Number(summary.frames_with_joint_violations ?? 0);
  const wrist = Number(summary.frames_with_wrist_overbend ?? 0);
  if (wrist > 0) {
    findings.push({ severity: "warn", title: `Wrist bends past its anatomical limit in ${plural(wrist, "frame")}`, short: "wrist overbends", evidence: `frames_with_wrist_overbend=${wrist}` });
  }
  if (joints > 0) {
    findings.push({ severity: "warn", title: `Finger joints exceed natural limits in ${plural(joints, "frame")}`, short: "finger joints overbend", evidence: `frames_with_joint_violations=${joints}` });
  }

  if (telemetry?.summary) {
    if (!col) findings.push({ severity: "pass", title: "No hand–weapon intersections in any frame", evidence: "max_colliding_polygons=0" });
    if (verdict.telekinesisFlags.length === 0) {
      findings.push({ severity: "pass", title: "Weapon parts move only when a hand touches them", evidence: "telekinesis_flags=[]" });
    }
    if (joints === 0 && wrist === 0) {
      findings.push({ severity: "pass", title: "Joints stay within anatomical limits", evidence: "joint/wrist violations=0" });
    }
  }

  const order = { fail: 0, warn: 1, pass: 2 };
  findings.sort((a, b) => order[a.severity] - order[b.severity]);

  const fails = findings.filter((f) => f.severity === "fail");
  const warns = findings.filter((f) => f.severity === "warn");
  let headline;
  let tone;
  if (fails.length) {
    const shorts = [...new Set(fails.map((f) => f.short))].slice(0, 2);
    headline = `Fails — ${shorts.join(", ")}.`;
    tone = "fail";
  } else if (warns.length) {
    headline = "Passes the hard checks, with caveats.";
    tone = "warn";
  } else {
    headline = "Clean run — no hard failures detected.";
    tone = "pass";
  }

  if (judge?.mode === "dry-run") {
    notes.push("Scored by the legacy heuristic dry-run judge. Treat the score as provisional until geometry-grader-v1 re-scores it.");
  } else if (judge?.mode === "live") {
    notes.push("Scored by the optional VLM layer, not the official geometry grader, so it is not ranked.");
  }
  const sceneInfo = telemetry?.scene;
  if (Array.isArray(run?.clip_range) && sceneInfo) {
    const [a, b] = run.clip_range;
    const fs = Number(sceneInfo.frame_start ?? 1);
    const fe = Number(sceneInfo.frame_end ?? fs);
    if (a > fs || b < fe) {
      notes.push(`The 3D view plays frames ${a}–${b} of a ${fe - fs + 1}-frame fixture; the score and findings cover all ${fe - fs + 1} frames.`);
    }
  }
  return { headline, tone, findings, notes };
}
